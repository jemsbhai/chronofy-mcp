"""Reject invalid configurations and keep tool inputs out of diagnostics."""

import asyncio
import io
import json
import socket
from pathlib import Path
from typing import Any

import httpx2
import pytest
from mcp import Client, MCPError
from mcp.types import INTERNAL_ERROR

from chronofy_mcp import cli
from chronofy_mcp.engine import TOOLS
from chronofy_mcp.server import catalog, create_server
from chronofy_mcp.transport import HOST, MAX_BYTES, Protection, _BoundedInput, http_app

ROOT = Path(__file__).resolve().parents[1]
SECRET = "synthetic-private-value"


@pytest.mark.parametrize(
    "args",
    [
        ["--host", HOST],
        ["--port", "8080"],
        ["--response", "sse"],
        ["--transport", "sse", "--response", "sse"],
        ["--transport", "streamable-http", "--host", "0.0.0.0"],
        ["--transport", "sse", "--host", "::"],
        ["--transport", "streamable-http", "--port", "0"],
        ["--transport", "streamable-http", "--port", "65536"],
        ["--transport", "http"],
        ["--trans", "sse"],
    ],
)
def test_cli_rejects_unsafe_or_ambiguous_settings(args: list[str]) -> None:
    with pytest.raises(SystemExit) as error:
        cli.main(args)
    assert error.value.code == 2


class _Reject:
    async def verify_token(self, token: str) -> None:
        return None


@pytest.mark.parametrize(
    ("issuer", "resource"),
    [
        ("http://issuer.invalid", "https://service.invalid/mcp"),
        ("https://issuer.invalid", "http://service.invalid/mcp"),
        ("https://issuer.invalid", "https://service.invalid/other"),
        ("https://issuer.invalid?x=1", "https://service.invalid/mcp"),
        ("https://issuer.invalid", "https://secret@service.invalid/mcp"),
        ("https://issuer.invalid", "https://service.invalid/mcp#x"),
    ],
)
def test_protected_configuration(issuer: str, resource: str) -> None:
    with pytest.raises(ValueError):
        http_app(8000, protection=Protection(issuer, resource, _Reject()))


def test_no_silent_fallback() -> None:
    issuer, audience = "https://issuer.invalid", "https://service.invalid/mcp"
    with pytest.raises(ValueError):
        http_app(8000, protection=Protection(issuer, audience, None))
    with pytest.raises(ValueError):
        http_app(8000, transport="sse", protection=Protection(issuer, audience, _Reject()))
    with pytest.raises(ValueError):
        http_app(0)
    with pytest.raises(ValueError):
        http_app(8000, response="other")
    with pytest.raises(ValueError):
        http_app(8000, transport="other")


@pytest.mark.parametrize("peer", ["192.0.2.1", "127.0.0.2", "::1"])
def test_forwarded_headers_cannot_authorize_network_peers(peer: str) -> None:
    async def attempt() -> None:
        transport = httpx2.ASGITransport(app=http_app(8000), client=(peer, 1234))
        async with httpx2.AsyncClient(transport=transport, trust_env=False) as http:
            reply = await http.post(
                "http://127.0.0.1:8000/mcp", json={}, headers={"X-Forwarded-For": HOST}
            )
            assert reply.status_code == 403

    asyncio.run(attempt())


def test_binary_line_limit_and_resynchronization() -> None:
    async def read() -> list[str]:
        valid = b"{}" + b" " * (MAX_BYTES - 3) + b"\n"
        stream = io.TextIOWrapper(
            io.BytesIO(b" " * (3 * MAX_BYTES) + b"{}\n" + valid + b"\xff\n{}\n")
        )
        return [line async for line in _BoundedInput(stream)]

    assert list(map(len, asyncio.run(read()))) == [MAX_BYTES, 3]


def test_catalog_is_independent() -> None:
    tools = catalog().tools
    tools[0].input_schema.clear()
    assert catalog().tools[0].input_schema["type"] == "object"


@pytest.mark.parametrize("name", TOOLS)
def test_no_external_io_in_tool(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    sample = json.loads((ROOT / "examples" / f"{name}.json").read_text(encoding="utf-8"))
    model, _, run, _ = TOOLS[name]

    def denied(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("unexpected I/O")

    with monkeypatch.context() as restricted:
        restricted.setattr(socket, "socket", denied)
        restricted.setattr(socket, "getaddrinfo", denied)
        restricted.setattr("builtins.open", denied)
        restricted.setattr(io, "open", denied)
        restricted.setattr("subprocess.Popen", denied)
        data = model.model_validate(sample["arguments"])
        assert run(data).model_dump_json() == run(data).model_dump_json()


def test_invalid_keys_values_and_internal_exceptions_are_private(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    name = "validate_as_of"
    args = json.loads((ROOT / "examples" / f"{name}.json").read_text(encoding="utf-8"))["arguments"]

    def fail(_: object) -> None:
        raise RuntimeError(SECRET)

    async def calls() -> None:
        async with Client(create_server()) as client:
            for unsafe in (
                {SECRET: SECRET},
                {"policy": {"curve": SECRET, "seconds": 1}},
                {"evidence": [{"id": SECRET, "path": "../../" + SECRET}]},
                {"url": "https://example.invalid/" + SECRET},
                {"callback": SECRET},
            ):
                result = await client.call_tool(name, args | unsafe)
                assert result.is_error and result.structured_content is None
                assert SECRET not in result.model_dump_json()
            request, response, _, description = TOOLS[name]
            monkeypatch.setitem(TOOLS, name, (request, response, fail, description))
            with pytest.raises(MCPError) as error:
                await client.call_tool(name, args)
            assert error.value.code == INTERNAL_ERROR
            assert SECRET not in str(error.value)

    asyncio.run(calls())
    assert SECRET not in caplog.text
