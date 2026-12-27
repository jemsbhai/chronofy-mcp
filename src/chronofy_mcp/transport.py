"""Constrain the official SDK's transports to local, bounded requests."""

from __future__ import annotations

import json
import math
import re
import sys
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Literal, TextIO, cast

import anyio
from mcp import stdio_server
from mcp.server import Server
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.sse import SseServerTransport
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl
from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.responses import Response
from starlette.routing import Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .server import create_server

HOST = "127.0.0.1"
MAX_BYTES = 256 * 1024


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    mapping = dict(pairs)
    if len(mapping) != len(pairs):
        raise ValueError("duplicate key")
    return mapping


def _check_shape(value: Any, depth: int = 0) -> None:
    if depth > 32:
        raise ValueError("too deep")
    if isinstance(value, dict | list):
        if len(value) > 256:
            raise ValueError("too many entries")
        for item in value.values() if isinstance(value, dict) else value:
            _check_shape(item, depth + 1)
    elif isinstance(value, float) and not math.isfinite(value):
        raise ValueError("non-finite number")


def _checked(body: bytes) -> str:
    text = body.decode("utf-8")
    _check_shape(json.loads(text, object_pairs_hook=_unique))
    return text


class _BoundedInput(anyio.AsyncFile[str]):
    """Read binary lines in bounded chunks before SDK JSON-RPC parsing."""

    async def __aiter__(self) -> AsyncIterator[str]:
        read = cast(TextIO, self.wrapped).buffer.readline
        while line := await anyio.to_thread.run_sync(read, MAX_BYTES + 1):
            if len(line) > MAX_BYTES:
                while line and not line.endswith(b"\n"):
                    line = await anyio.to_thread.run_sync(read, MAX_BYTES + 1)
                continue
            try:
                yield _checked(line)
            except (ValueError, RecursionError):
                # Drop malformed frames without passing attacker input to logs.
                continue


async def run_stdio() -> None:
    server = create_server()
    async with stdio_server(stdin=_BoundedInput(sys.stdin)) as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


class _Events:
    """ASGI endpoint for the SDK's legacy SSE stream."""

    def __init__(self, server: Server[Any], transport: SseServerTransport) -> None:
        self.server = server
        self.transport = transport

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async with self.transport.connect_sse(scope, receive, send) as (reader, writer):
            await self.server.run(reader, writer, self.server.create_initialization_options())


class _PostMessage:
    def __init__(self, transport: SseServerTransport) -> None:
        self.transport = transport

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self.transport.handle_post_message(scope, receive, send)


@dataclass(frozen=True)
class Protection:
    """Trusted host integration only. The host supplies a local OAuth token verifier."""

    issuer: str
    resource: str
    verifier: TokenVerifier

    def settings(self) -> AuthSettings:
        if not callable(getattr(self.verifier, "verify_token", None)):
            raise ValueError("a verifier is required")
        for url in (self.issuer, self.resource):
            parsed = AnyHttpUrl(url)
            if (
                parsed.scheme != "https"
                or parsed.username
                or parsed.password
                or parsed.fragment is not None
                or parsed.query is not None
            ):
                raise ValueError("expected an HTTPS URL without credentials, query or fragment")
        if AnyHttpUrl(self.resource).path != "/mcp":
            raise ValueError("resource path must be /mcp")
        return AuthSettings(
            issuer_url=AnyHttpUrl(self.issuer),
            resource_server_url=AnyHttpUrl(self.resource),
            required_scopes=["chronofy:read"],
            validate_token_resource=True,
        )

    async def verify_token(self, token: str) -> AccessToken | None:
        # The trusted verifier authenticates credentials. Require explicit,
        # matching claims before the SDK applies resource and scope checks.
        try:
            with anyio.fail_after(5):
                info = await self.verifier.verify_token(token)
            if (
                info is not None
                and info.token == token
                and info.expires_at is not None
                and info.expires_at > time.time()
                and info.resource == self.resource
                and (info.claims or {}).get("iss") == self.issuer
            ):
                return info
        except Exception:
            # Verifier exceptions can contain credential material.
            return None
        return None


class _Local:
    """Validate before routing, including error paths and requests without Origin."""

    def __init__(self, app: ASGIApp, authority: str, protected: bool) -> None:
        self.app = app
        self.authority = authority
        self.protected = protected

    def _allowed(self, scope: Scope, headers: Headers) -> bool:
        peer = scope.get("client")
        return bool(
            peer
            and peer[0] == HOST
            and "cookie" not in headers
            and "proxy-authorization" not in headers
            and len(headers.getlist("authorization")) <= (1 if self.protected else 0)
            and (
                not scope.get("query_string")
                or (
                    scope["path"] == "/messages/"
                    and re.fullmatch(rb"session_id=[a-zA-Z0-9_-]{1,64}", scope["query_string"])
                )
            )
            and headers.getlist("host") == [self.authority]
            and headers.getlist("origin") in ([], ["http://" + self.authority])
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        if not self._allowed(scope, headers):
            return await Response(status_code=403)(scope, receive, send)
        if scope["method"] != "POST":
            return await self.app(scope, receive, send)
        try:
            if int(headers.get("content-length", "0")) > MAX_BYTES:
                return await Response(status_code=413)(scope, receive, send)
            media = headers.getlist("content-type")
            if len(media) != 1 or media[0].split(";")[0].strip().lower() != "application/json":
                return await Response(status_code=415)(scope, receive, send)
            data = bytearray()
            with anyio.fail_after(10):
                while True:
                    part = await receive()
                    if part["type"] == "http.disconnect":
                        return
                    chunk = part.get("body", b"")
                    if len(data) + len(chunk) > MAX_BYTES:
                        return await Response(status_code=413)(scope, receive, send)
                    data.extend(chunk)
                    if not part.get("more_body"):
                        break
            body = bytes(data)
            _checked(body)
        except TimeoutError:
            return await Response(status_code=408)(scope, receive, send)
        except (ValueError, RecursionError):
            return await Response(status_code=400)(scope, receive, send)

        # After one read, preserve the original disconnect channel for SDK cancellation.
        pending = True

        async def replay() -> Message:
            nonlocal pending
            if pending:
                pending = False
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        await self.app(scope, replay, send)


def http_app(
    port: int,
    *,
    transport: Literal["streamable-http", "sse"] = "streamable-http",
    response: Literal["json", "sse"] = "json",
    protection: Protection | None = None,
) -> ASGIApp:
    if not 1 <= port <= 65535:
        raise ValueError("invalid port")
    if protection is not None and transport != "streamable-http":
        raise ValueError("protected mode requires Streamable HTTP")
    if response not in ("json", "sse"):
        raise ValueError("unsupported response")
    authority = HOST if port == 80 else f"{HOST}:{port}"
    settings = TransportSecuritySettings(
        allowed_hosts=[authority], allowed_origins=["http://" + authority]
    )
    server = create_server()
    if transport == "streamable-http":
        app = server.streamable_http_app(
            auth=protection.settings() if protection is not None else None,
            token_verifier=protection,
            stateless_http=True,
            json_response=response == "json",
            json_cancel_on_disconnect=True,
            max_request_body_size=MAX_BYTES,
            transport_security=settings,
        )
    elif transport == "sse":
        legacy = SseServerTransport(
            "/messages/", security_settings=settings, max_request_body_size=MAX_BYTES
        )
        app = Starlette(
            routes=[
                Route("/sse", endpoint=_Events(server, legacy), methods=["GET"]),
                Route("/messages/", endpoint=_PostMessage(legacy), methods=["POST"]),
            ]
        )
    else:
        raise ValueError("unsupported transport")
    app.router.redirect_slashes = False
    return _Local(app, authority, protection is not None)
