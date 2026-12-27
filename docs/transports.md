# Connect an MCP host

Use a local Python environment with the server installed. The examples run
from the source tree. The client accepts zero or more JSON request files,
prints each result to stdout and reports progress to stderr. It reads the
files itself. Server tools never open paths.

| Select | Host connection | Response | Typical use |
| --- | --- | --- | --- |
| `stdio` (default) | Spawn a process | One JSON-RPC message per line | A single local host |
| `streamable-http --response json` | POST `/mcp` | Single JSON response | Short calls, simplest proxy behavior |
| `streamable-http --response sse` | POST `/mcp` | Request-scoped SSE when progress is sent, otherwise JSON possible | A client displaying progress |
| `sse` | GET `/sse`, POST to the returned endpoint | Long-lived event stream | An older client that requires HTTP+SSE |

## Local stdio

```sh
python examples/client.py examples/validate_as_of.json
```

A host can launch `chronofy-mcp`, `chronofy-mcp --transport stdio` or
`python -m chronofy_mcp` in the installed environment. Running that command
by hand waits for input. Let the host own stdin and stdout. Reserve stdout
for MCP frames. Close stdin to end a session. In a GUI host with its own
PATH, use the full path to the virtual environment executable. A stdio
client cancels a pending request using `notifications/cancelled`.

## Streamable HTTP

Run the server in one terminal. In another, use the client with the same
Python environment and port. Stop a server with Ctrl+C. These examples use
separate ports so they can run together.

**JSON**

```sh
chronofy-mcp --transport streamable-http --response json --port 8000
```

```sh
python examples/client.py --transport streamable-http --port 8000 examples/validate_as_of.json
```

**SSE-capable responses**

```sh
chronofy-mcp --transport streamable-http --response sse --port 8001
```

```sh
python examples/client.py --transport streamable-http --port 8001 examples/rank_evidence.json
```

Both use a single `/mcp` URL. For example, pass
`http://127.0.0.1:8001/mcp` to the host's Streamable HTTP setting.
The example requests progress for HTTP tool calls. With the SSE option,
a successful modern call emits a completion notification and the final
result on that POST. The connection can then be reused. Discovery, errors
and short calls without a progress token can return JSON. This is the
official SDK 2.4.1 behavior. Always accept both response media types.

The [2026-07-28 binding](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http)
uses independent requests and no protocol session. Clients send
`Accept: application/json, text/event-stream` and `Content-Type: application/json`.
The SDK fills in per-request `_meta` with version, client identity and
capabilities. It mirrors routing metadata in `MCP-Protocol-Version`,
`Mcp-Method` and, where applicable, `Mcp-Name`. Keep headers and body
consistent. An old initialize-only request is a different protocol revision.
Closing the modern response signals cancellation. Work already completed
cannot be interrupted. No pending write needs rollback.

## Optional compatibility mode

Enable this only for a host that requires the
[original HTTP+SSE binding](https://modelcontextprotocol.io/specification/2024-11-05/basic/transports).
It uses the SDK's `SseServerTransport`. No legacy endpoints are mounted
when starting the other two modes.

```sh
chronofy-mcp --transport sse --port 8002
```

```sh
python examples/client.py --transport sse --port 8002 examples/recommend_refresh.json
```

Give the host `http://127.0.0.1:8002/sse`. The first event tells the
client where to POST messages, including an ephemeral session ID. Treat
that URL as sensitive. Do not cache it or log query strings. Only one
local process should serve both routes. This mode is unavailable with
the protected ASGI configuration.

## Migrate an older client

1. Upgrade the host's SDK and select Streamable HTTP. Switch its URL from
   `/sse` to `/mcp`. Remove any separate message endpoint and cached ID.
2. Let the client perform discovery or negotiate an older revision.
   Python SDK 2.4.1 supports modern `server/discover` and handshake
   revisions 2024-11-05, 2025-03-26, 2025-06-18 and 2025-11-25.
   Streamable HTTP first appeared in 2025-03-26. The older HTTP path here
   is stateless and offers no resumption or standalone GET stream on `/mcp`.
3. List tools, then call one with explicit clocks. Check for an MCP error
   and `isError` before using `structuredContent`. For text-only clients,
   the first text block of a successful call contains the same JSON.
   Remove the legacy listener after migration.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| The CLI is quiet | stdio waits for a host. For HTTP, try the appropriate client command. The CLI suppresses SDK and access logs to keep records and session IDs private. |
| Cannot install or import | Verify CPython 3.11 or 3.12 and run `python -m pip check` in the environment used by the host. |
| HTTP 403 | Use `127.0.0.1` with the actual port. Remove credentials and cookies from the demo. Check for an invalid or duplicated Origin or Host. |
| 404 or 405 | Match the selected transport. Modern operations POST to `/mcp`. The original GET stream is available only in compatibility mode. |
| 400, 406 or 415 | Use the SDK to populate the metadata, method and name. Check the version, JSON media type and both accepted media types. |
| 408, 413 or 503 | Send the body within ten seconds. Split large batches at the host, retaining complete citation groups. Reduce concurrency. |
| No SSE progress | Set `--response sse` and provide a progress callback as in the client. Avoid buffering and compression on an SSE proxy. |
| Invalid arguments | Inspect `tools/list` and [semantic checks](tools.md). Send offset timestamps, unique IDs and a single policy per batch. |
| No ranking | Inspect `results` for hard failures and low scores. Keep an empty result if there is no applicable source. |

See the [official SDK](https://github.com/modelcontextprotocol/python-sdk)
and [MCP transport overview](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports)
for details of the bindings.
