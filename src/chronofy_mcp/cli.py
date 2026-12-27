"""Command line entry point. No config files, environment credentials or dynamic imports."""

import argparse
import logging
from collections.abc import Sequence

import anyio
import uvicorn

from . import __version__
from .transport import HOST, http_app, run_stdio


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="chronofy-mcp", description="Local read-only temporal tools", allow_abbrev=False
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--transport",
        choices=("stdio", "streamable-http", "sse"),
        default="stdio",
        help="stdio (default), Streamable HTTP, or legacy HTTP+SSE",
    )
    parser.add_argument(
        "--response",
        choices=("json", "sse"),
        help="Streamable HTTP POST response format (default json)",
    )
    parser.add_argument("--host", choices=(HOST,), help="HTTP loopback only")
    parser.add_argument("--port", type=int, help="HTTP port (default 8000)")
    args = parser.parse_args(argv)
    if args.transport != "streamable-http" and args.response:
        parser.error("--response requires --transport streamable-http")
    if args.transport == "stdio" and (args.host or args.port is not None):
        parser.error("--host and --port require an HTTP transport")
    port = 8000 if args.port is None else args.port
    if not 1 <= port <= 65535:
        parser.error("--port must be between 1 and 65535")

    # The SDK can log rejected request IDs or bodies. Silence application logs in
    # the standalone process and keep both wire content and session URLs private.
    logging.disable(logging.CRITICAL)
    if args.transport == "stdio":
        anyio.run(run_stdio)
        return
    app = http_app(port, transport=args.transport, response=args.response or "json")
    uvicorn.run(
        app,
        host=HOST,
        port=port,
        access_log=False,
        proxy_headers=False,
        server_header=False,
        ws="none",
        limit_concurrency=32,
        timeout_keep_alive=5,
        timeout_graceful_shutdown=5,
        workers=1,
    )
