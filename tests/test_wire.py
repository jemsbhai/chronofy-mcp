"""Public-client round trips and raw framing checks against real CLI subprocesses."""

from __future__ import annotations

import asyncio
import json
import re
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Any

import httpx2
import pytest
from jsonschema import Draft202012Validator
from mcp import Client, MCPError, StdioServerParameters, types
from mcp.client.sse import sse_client
from mcp.client.stdio import get_default_environment, stdio_client

COMMAND = [sys.executable, "-m", "chronofy_mcp"]
VERSION = "2026-07-28"
CANARY = "test-only-do-not-echo-41179"
TOOL_NAMES = {
    "validate_as_of",
    "rank_evidence",
    "recommend_refresh",
    "explain_validity",
    "verify_reasoning_trace",
}
AT = "2026-05-12T18:00:00Z"


def arguments(record_id: str = "a") -> dict[str, Any]:
    return {
        "as_of": AT,
        "valid_at": AT,
        "evidence": [
            {
                "id": record_id,
                "source": "desk",
                "observed_at": AT,
                "known_from": AT,
                "valid_from": AT,
            }
        ],
        "policy": {"curve": "ttl", "seconds": 300},
    }


@pytest.fixture(autouse=True)
def loopback_only(monkeypatch: pytest.MonkeyPatch) -> None:
    # Keep the SDK's own HTTP clients off ambient proxies, including in CI.
    for key in ("http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(key, raising=False)
        monkeypatch.delenv(key.upper(), raising=False)


@contextmanager
def serve(mode: str, command: list[str] = COMMAND) -> Iterator[str]:
    """Run a loopback-only server, never relying on startup log text."""
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    transport = ["sse"] if mode == "legacy" else ["streamable-http", "--response", mode]
    with tempfile.TemporaryFile() as log:
        proc = subprocess.Popen(
            [*command, "--transport", *transport, "--port", str(port)],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            env=get_default_environment(),
        )
        try:
            deadline = time.monotonic() + 20
            while True:
                if proc.poll() is not None or time.monotonic() > deadline:
                    pytest.fail(f"{mode} server failed to start (return code {proc.poll()})")
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.25):
                        break
                except OSError:
                    time.sleep(0.05)
            yield f"http://127.0.0.1:{port}"
        finally:
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                pytest.fail("Server did not stop after termination")
            log.seek(0)
            output = log.read()
            assert CANARY.encode() not in output
            assert b"session_id=" not in output
            assert b"Traceback" not in output


@pytest.fixture(scope="module", params=["json", "sse"])
def streamable(request: pytest.FixtureRequest) -> Iterator[tuple[str, str]]:
    with serve(request.param) as base:
        yield base, request.param


@pytest.fixture(scope="module")
def legacy() -> Iterator[str]:
    with serve("legacy") as base:
        yield base


async def exercise(client: Client, mode: str) -> None:
    async with asyncio.timeout(30), client:
        assert client.protocol_version == ("2025-11-25" if mode == "legacy" else VERSION)
        assert client.server_capabilities.tools is not None
        tools = (await client.list_tools()).tools
        assert len(tools) == len(TOOL_NAMES)
        assert {t.name for t in tools} == TOOL_NAMES

        async def call(tool: types.Tool, index: int) -> None:
            assert tool.description and tool.annotations
            assert tool.annotations.read_only_hint is True
            assert tool.annotations.open_world_hint is False
            assert tool.annotations.destructive_hint is False
            assert tool.annotations.idempotent_hint is True
            assert tool.output_schema
            for schema in (tool.input_schema, tool.output_schema):
                Draft202012Validator.check_schema(schema)
                assert schema["type"] == "object"
            assert "as_of" in tool.input_schema["required"]
            assert tool.input_schema["additionalProperties"] is False
            record_id = f"record-{index}"
            args = arguments(record_id)
            if tool.name == "verify_reasoning_trace":
                args["steps"] = [[record_id]]
            Draft202012Validator(tool.input_schema).validate(args)
            result = await client.call_tool(tool.name, args)
            assert not result.is_error
            data = result.structured_content
            assert data is not None
            Draft202012Validator(tool.output_schema).validate(data)
            assert data["chronofy_version"] == "0.2.0"
            assert data["results"][0]["id"] == record_id
            assert data["results"][0]["accepted"] is True
            assert len(result.content) == 1
            item = result.content[0]
            assert isinstance(item, types.TextContent)
            assert json.loads(item.text) == data

        # Different input IDs distinguish actual responses even under concurrent dispatch.
        await asyncio.gather(*(call(tool, i) for i, tool in enumerate(tools)))
        for extra in ({"as_of": CANARY}, {CANARY: "unknown-field"}, {"limit": True}):
            invalid = await client.call_tool("rank_evidence", arguments() | extra)
            assert invalid.is_error and invalid.content
            assert CANARY not in invalid.model_dump_json()
            assert invalid.structured_content is None
        with pytest.raises(MCPError) as exc:
            await client.call_tool("unknown_tool", {})
        assert exc.value.code == types.INVALID_PARAMS
        again = await client.call_tool("rank_evidence", arguments())
        assert again.structured_content and again.structured_content["ranked_ids"] == ["a"]


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_stdio_sdk(mode: str) -> None:
    params = StdioServerParameters(command=COMMAND[0], args=COMMAND[1:])
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as log:
        asyncio.run(exercise(Client(stdio_client(params, errlog=log), mode=mode), mode))
        log.seek(0)
        output = log.read()
        assert CANARY not in output and "Traceback" not in output


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_streamable_sdk(streamable: tuple[str, str], mode: str) -> None:
    base, _ = streamable
    asyncio.run(exercise(Client(base + "/mcp", mode=mode), mode))


def test_legacy_sse_sdk(legacy: str) -> None:
    asyncio.run(exercise(Client(sse_client(legacy + "/sse"), mode="legacy"), "legacy"))


def request_body() -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": 42,
        "method": "tools/call",
        "params": {
            "name": "validate_as_of",
            "arguments": arguments(),
            "_meta": {
                "io.modelcontextprotocol/protocolVersion": VERSION,
                "io.modelcontextprotocol/clientInfo": {
                    "name": "wire-test",
                    "version": "1",
                },
                "io.modelcontextprotocol/clientCapabilities": {},
            },
        },
    }


HEADERS = {
    "MCP-Protocol-Version": VERSION,
    "Mcp-Method": "tools/call",
    "Mcp-Name": "validate_as_of",
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
}


def test_request_scoped_response(streamable: tuple[str, str]) -> None:
    base, mode = streamable
    with httpx2.Client(base_url=base, trust_env=False, headers=HEADERS) as http:
        payload = request_body()
        payload["params"]["_meta"]["progressToken"] = "test-progress"
        response = http.post("/mcp", json=payload, headers={"Origin": base})
        assert response.status_code == 200
        assert "mcp-session-id" not in response.headers
        if mode == "json":
            assert response.headers["content-type"].startswith("application/json")
            reply = response.json()
        else:
            # Reading to EOF also proves the response does not open a permanent SSE channel.
            assert response.headers["content-type"].startswith("text/event-stream")
            lines = [line for line in response.text.splitlines() if line.startswith("data:")]
            events = [json.loads(line.removeprefix("data:")) for line in lines]
            assert len(events) >= 2
            for event in events[:-1]:
                assert event["method"] == "notifications/progress"
                assert event["params"]["progressToken"] == "test-progress"
            reply = events[-1]
            # SDK 2.4.1 returns JSON for short requests without a progress event.
            quick = http.post("/mcp", json=request_body())
            assert quick.headers["content-type"].startswith("application/json")
            assert (
                quick.json()["result"]["structuredContent"] == reply["result"]["structuredContent"]
            )
        assert reply["jsonrpc"] == "2.0" and reply["id"] == 42
        assert reply["result"]["resultType"] == "complete"
        assert reply["result"]["structuredContent"]["results"][0]["accepted"]
        assert http.get("/mcp").status_code == 405
        assert http.get("/sse").status_code == 404


def test_header_and_version_checks(streamable: tuple[str, str]) -> None:
    base, _ = streamable
    with httpx2.Client(base_url=base, trust_env=False, headers=HEADERS) as http:
        for headers in ({"Mcp-Method": "tools/list"}, {"Mcp-Name": "rank_evidence"}):
            mismatch = http.post("/mcp", json=request_body(), headers=headers)
            assert mismatch.status_code == 400
            assert mismatch.json()["error"]["code"] == types.HEADER_MISMATCH
        body = request_body()
        body["params"]["_meta"]["io.modelcontextprotocol/protocolVersion"] = "2099-12-01"
        version = http.post("/mcp", json=body, headers={"MCP-Protocol-Version": "2099-12-01"})
        assert version.status_code == 400
        assert version.json()["error"]["code"] == types.UNSUPPORTED_PROTOCOL_VERSION
        assert VERSION in version.json()["error"]["data"]["supported"]
        assert http.post("/mcp", json=[request_body()]).status_code == 400
        for malformed in (
            b"{",
            b"\xff",
            b'{"id": 1, "id": 2}',
            b'{"x": NaN}',
            b'{"x": 1e999}',
            b"[" * 34 + b"]" * 34,
            json.dumps(list(range(257))).encode(),
        ):
            assert http.post("/mcp", content=malformed).status_code == 400
        wrong_type = http.post("/mcp", json=request_body(), headers={"Content-Type": "text/plain"})
        assert wrong_type.status_code == 415


def check_guards(base: str, path: str) -> None:
    with httpx2.Client(base_url=base, trust_env=False, headers=HEADERS) as http:
        for headers in (
            {"Host": "other.invalid"},
            {"Authorization": f"Bearer {CANARY}"},
            {"Cookie": f"session={CANARY}"},
            {"Proxy-Authorization": f"Bearer {CANARY}"},
            {"Origin": "null"},
            {"Origin": "http://127.0.0.1:1"},
            {"Origin": "https://other.invalid"},
            [("Origin", base), ("Origin", "https://other.invalid")],
        ):
            rejected = http.post(path, json=request_body(), headers=headers)
            assert rejected.status_code == 403
            assert CANARY not in rejected.text and CANARY not in str(rejected.headers)
        assert http.post(path + "?token=unused", json=request_body()).status_code == 403
        oversized = b" " * (256 * 1024 + 1)
        assert http.post(path, content=oversized).status_code == 413
        # Chunked body, without a Content-Length hint.
        chunks = iter([oversized[:-1], oversized[-1:]])
        assert http.post(path, content=chunks).status_code == 413


def test_streamable_guards(streamable: tuple[str, str]) -> None:
    base, _ = streamable
    check_guards(base, "/mcp")


def test_legacy_guards(legacy: str) -> None:
    check_guards(legacy, "/messages/")
    with httpx2.Client(base_url=legacy, trust_env=False, headers=HEADERS) as http:
        assert http.get("/sse", headers={"Origin": "null"}).status_code == 403
        assert http.post("/mcp", json=request_body()).status_code == 404
        assert http.post("/messages/", json=request_body()).status_code == 400
        invalid = http.post("/messages/", params={"session_id": CANARY}, json=request_body())
        assert invalid.status_code == 400 and CANARY not in invalid.text
        for query in ("session_id=a&session_id=b", "session_id=a&token=unused"):
            assert http.post("/messages/?" + query, json=request_body()).status_code == 403


@asynccontextmanager
async def stdio_process(command: list[str]) -> AsyncIterator[asyncio.subprocess.Process]:
    proc = await asyncio.create_subprocess_exec(
        *command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=get_default_environment(),
        limit=512 * 1024,
    )
    try:
        async with asyncio.timeout(20):
            yield proc
            assert proc.stdin
            proc.stdin.close()
            tail, log = await proc.communicate()
            assert proc.returncode == 0 and tail == b""
            assert CANARY.encode() not in log and b"Traceback" not in log
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.communicate()


def line(message: dict[str, Any]) -> bytes:
    return json.dumps(message).encode() + b"\n"


def initialize(revision: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": revision,
            "clientInfo": {"name": "old-client", "version": "1"},
            "capabilities": {},
        },
    }


def test_original_sse_handshake(legacy: str) -> None:
    with httpx2.Client(base_url=legacy, trust_env=False) as http, http.sse("/sse") as stream:
        events = iter(stream)
        endpoint = next(events)
        assert endpoint.event == "endpoint"
        assert re.fullmatch(r"/messages/[?]session_id=[0-9a-f]{32}", endpoint.data)
        assert http.post(endpoint.data, json=initialize("2024-11-05")).status_code == 202
        event = next(events)
        assert event.event == "message"
        assert json.loads(event.data)["result"]["protocolVersion"] == "2024-11-05"
        ready = {"jsonrpc": "2.0", "method": "notifications/initialized"}
        assert http.post(endpoint.data, json=ready).status_code == 202
        call = request_body()
        del call["params"]["_meta"]
        assert http.post(endpoint.data, json=call).status_code == 202
        result = json.loads(next(events).data)
        assert result["id"] == 42
        assert json.loads(result["result"]["content"][0]["text"])["results"][0]["accepted"]


@pytest.mark.parametrize("revision", ["2024-11-05", "2025-03-26", "2025-06-18"])
def test_old_stdio_handshake(revision: str) -> None:
    async def run() -> None:
        async with stdio_process(COMMAND) as proc:
            assert proc.stdin and proc.stdout
            proc.stdin.write(line(initialize(revision)))
            reply = json.loads(await proc.stdout.readline())
            assert reply["id"] == 1
            assert reply["result"]["protocolVersion"] == revision
            assert "tools" in reply["result"]["capabilities"]
            proc.stdin.write(line({"jsonrpc": "2.0", "method": "notifications/initialized"}))
            call = request_body()
            del call["params"]["_meta"]
            proc.stdin.write(line(call))
            reply = json.loads(await proc.stdout.readline())
            assert reply["id"] == 42
            # Old clients can use the text fallback without knowing about structuredContent.
            data = json.loads(reply["result"]["content"][0]["text"])
            assert data["results"][0]["accepted"] is True

    asyncio.run(run())


def test_stdio_recovers_after_invalid_frames() -> None:
    async def run() -> None:
        async with stdio_process(COMMAND) as proc:
            assert proc.stdin and proc.stdout
            # The tail of a discarded oversize line must not become a separate call.
            proc.stdin.write(b" " * (256 * 1024 + 1) + line(request_body() | {"id": 41}))
            proc.stdin.write(b"{\xff\n" + CANARY.encode() + b"\n")
            proc.stdin.write(line(request_body()).replace(b'"id": 42', b'"id": 42, "id": 43'))
            valid = request_body()
            valid["id"] = 44
            valid["params"]["arguments"]["evidence"][0]["withdrawn_at"] = AT
            proc.stdin.write(line(valid))
            await proc.stdin.drain()
            reply = json.loads(await proc.stdout.readline())
            assert reply["id"] == 44
            decision = reply["result"]["structuredContent"]["results"][0]
            assert decision["eligible"] is False and decision["score"] is None
            assert decision["reasons"] == ["withdrawn"]

    asyncio.run(run())


# This test-only entry point holds the first call at a known cancellation point.
# Real process boundaries and transports, with no sleeps to guess when work starts.
def serve_paused(directory: Path) -> None:
    from chronofy_mcp import cli, server

    original = server.call_tool
    started = directory / "started"

    async def paused(ctx: Any, params: Any) -> Any:
        if not started.exists():
            started.touch()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                (directory / "cancelled").touch()
                raise
        return await original(ctx, params)

    server.call_tool = paused
    cli.main()


async def wait_marker(marker: Path) -> None:
    async with asyncio.timeout(10):
        while not marker.exists():
            await asyncio.sleep(0.01)


def paused_command(directory: Path) -> list[str]:
    return [sys.executable, __file__, str(directory)]


def test_cancel_stdio(tmp_path: Path) -> None:
    async def run() -> None:
        async with stdio_process(paused_command(tmp_path)) as proc:
            assert proc.stdin and proc.stdout
            proc.stdin.write(line(request_body()))
            await wait_marker(tmp_path / "started")
            proc.stdin.write(
                line(
                    {
                        "jsonrpc": "2.0",
                        "method": "notifications/cancelled",
                        "params": {"requestId": 42},
                    }
                )
            )
            await wait_marker(tmp_path / "cancelled")
            proc.stdin.write(line(request_body() | {"id": 43}))
            reply = json.loads(await proc.stdout.readline())
            assert reply["id"] == 43 and "result" in reply

    asyncio.run(run())


@pytest.mark.parametrize("mode", ["json", "sse"])
def test_cancel_http_on_disconnect(mode: str, tmp_path: Path) -> None:
    with serve(mode, paused_command(tmp_path)) as base:
        host = base.removeprefix("http://")
        payload = json.dumps(request_body()).encode()
        headers = HEADERS | {"Host": host, "Content-Length": str(len(payload))}
        preamble = "POST /mcp HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in headers.items())
        with socket.create_connection(("127.0.0.1", int(host.split(":")[1])), timeout=5) as stream:
            stream.sendall(preamble.encode() + b"\r\n" + payload)
            asyncio.run(wait_marker(tmp_path / "started"))
        asyncio.run(wait_marker(tmp_path / "cancelled"))
        with httpx2.Client(base_url=base, trust_env=False, headers=HEADERS) as http:
            response = http.post("/mcp", json=request_body() | {"id": 43})
            assert response.status_code == 200
            assert '"structuredContent"' in response.text


if __name__ == "__main__":
    serve_paused(Path(sys.argv.pop(1)))
