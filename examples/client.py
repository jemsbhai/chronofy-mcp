"""Small local MCP host. Start a subprocess or connect to the loopback demo."""

import argparse
import asyncio
import json
import sys
from pathlib import Path

import httpx2
from mcp import Client, StdioServerParameters
from mcp.client.sse import sse_client
from mcp.client.streamable_http import streamable_http_client


def local_http(
    headers: dict[str, str] | None = None,
    timeout: httpx2.Timeout | None = None,
    auth: httpx2.Auth | None = None,
) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(
        trust_env=False, headers=headers, timeout=timeout or httpx2.Timeout(15), auth=auth
    )


async def progress(progress: float, total: float | None, message: str | None) -> None:
    print(f"Completed {progress:g} of {total} batches", file=sys.stderr)


def connect(transport: str, port: int, http: httpx2.AsyncClient) -> Client:
    if transport == "stdio":
        return Client(StdioServerParameters(command=sys.executable, args=["-m", "chronofy_mcp"]))
    # Keep demo traffic on this machine even with ambient HTTP proxy settings.
    base = f"http://127.0.0.1:{port}"
    if transport == "sse":
        return Client(sse_client(base + "/sse", httpx_client_factory=local_http), mode="legacy")
    return Client(streamable_http_client(base + "/mcp", http_client=http))


async def run(transport: str, port: int, requests: list[Path]) -> None:
    async with asyncio.timeout(30), local_http() as http, connect(transport, port, http) as client:
        tools = (await client.list_tools()).tools
        if not requests:
            print(json.dumps([tool.name for tool in tools], indent=2))
            return
        for path in requests:
            request = json.loads(path.read_text(encoding="utf-8"))
            name = request["name"]
            if name not in {tool.name for tool in tools}:
                raise SystemExit("The server did not advertise the requested tool.")
            reply = await client.call_tool(
                name,
                request["arguments"],
                progress_callback=progress if transport == "streamable-http" else None,
            )
            if reply.is_error or not isinstance(reply.structured_content, dict):
                raise SystemExit("Tool call failed. Check the arguments against docs/tools.md.")
            print(json.dumps(reply.structured_content, indent=2, allow_nan=False))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--transport", choices=["stdio", "streamable-http", "sse"], default="stdio")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument(
        "requests", type=Path, nargs="*", help="local JSON files, or omit to list tools"
    )
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Invalid port")
    asyncio.run(run(args.transport, args.port, args.requests))


if __name__ == "__main__":
    main()
