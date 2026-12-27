# Security and deployment

## Threat model

The standalone CLI is for a trusted, single-user machine. Prefer stdio.
The HTTP demos listen on `127.0.0.1`. Any process able to reach that
socket can call all tools without a login. On shared machines, use
process isolation and stdio. Do not expose the CLI port through a tunnel,
container port map or unauthenticated proxy.

The server has no evidence store, model provider, fetcher or tool for
making changes. Inputs describe metadata and reference IDs. The host must
authorize access to each version **before** it constructs a request.
Results can echo IDs of excluded records. Explanations include normalized
records. Do not provide secrets, private reasoning, customer identifiers
or source documents. Use opaque IDs and keep their mapping in the host.
Limit the process's environment and filesystem permissions. An offline
deployment can deny outbound network connections.

- Policy selection is a closed set of curves. The wire format accepts no
  arbitrary Python, import paths, file paths, plugins, shell commands or
  fetch URLs. Use a trusted host to choose times, weights and thresholds.
- An HTTP body or stdio line, including its newline, is limited to
  256 KiB. UTF-8 JSON must have unique object keys, finite numbers, at
  most 256 members per container and depth at most 32 from root depth
  zero. Tighter domain limits apply. See [tool contracts](docs/tools.md).
  Malformed or oversized stdio frames are discarded. Set a client deadline.
- The CLI bounds HTTP body reception to ten seconds, sets Uvicorn's
  concurrency limit to 32 and disables forwarded-header trust, access logs
  and WebSockets. The CLI suppresses Python logging. Embedding applications
  must configure their own logging and tracing to omit request bodies, IDs,
  tokens, input values and session URLs. Use aggregate counts and latency.
- The peer must be `127.0.0.1` and Host must match the literal address and
  configured port (port 80 omitted). Origin may be absent or exactly
  `http://127.0.0.1:PORT` with the same port rule. Missing Host, duplicate
  headers, arbitrary websites and `Origin: null` fail closed. No browser
  CORS permission is granted. CLI demos refuse Authorization, cookies and
  proxy credentials. Only the legacy POST route accepts a session query.

## Protected Streamable HTTP integration

A shared deployment requires a trusted operator, TLS, an OAuth 2.1
authorization server and an implementation of the official SDK's
`TokenVerifier`. These are external responsibilities. The following
factory illustrates the integration. Example domains are placeholders.
There is no command-line switch to import a verifier or load credentials.

```python
from mcp.server.auth.provider import TokenVerifier
from starlette.types import ASGIApp

from chronofy_mcp.transport import Protection, http_app


def build_backend(verifier: TokenVerifier) -> ASGIApp:
    return http_app(
        8000,
        response="sse",
        protection=Protection(
            issuer="https://issuer.example.test/oauth",
            resource="https://service.example.test/mcp",
            verifier=verifier,
        ),
    )
```

Use a maintained OAuth validation library with a fixed issuer, configured
algorithms and trusted rotating public keys. Validate the signature,
issuer, audience, validity period, revocation policy and caller identity
locally. Never use a URL from a token as a key source. Pass authenticated
SDK `AccessToken` records with `claims["iss"]`, `resource`, `expires_at`,
`token` and `scopes`. The adapter checks the original token, exact issuer
and resource, and future Unix expiry. The SDK requires `chronofy:read` on
every call. Missing, expired or invalid credentials yield 401. A missing
scope yields 403. Multiple credential headers are refused. Verification
has a five-second cooperative deadline. Do not block the event loop.

Expose the protected application through an isolated reverse proxy only.

1. Bind the ASGI worker to `127.0.0.1:8000` with proxy-header trust off.
   Keep its port private. Restrict the upstream to the trusted proxy.
   Run current security patches and set process, memory, concurrency,
   header, connection and per-principal rate limits.
2. Terminate HTTPS at the proxy. Validate the public Host and every
   supplied Origin against an exact HTTPS allowlist before forwarding.
   Reject duplicates and disallowed origins with 403. Only after validation,
   set the internal Host to `127.0.0.1:8000` and remove the checked Origin.
   Discard spoofed forwarding headers. Never rewrite unchecked origins.
3. Route POST `/mcp` and GET `/.well-known/oauth-protected-resource/mcp`.
   Forward a single Authorization header to the protected application.
   Preserve the method, body, MCP headers, `WWW-Authenticate` and status.
   Do not pass tokens to tools or other services. Do not cache or buffer
   event streams. Propagate disconnects. Do not expose legacy SSE.
4. Verify metadata, denied calls, tenant isolation and cancellations in
   your own staging environment. Enable redaction throughout the proxy,
   identity provider and observability pipeline. Audit scopes and tool
   exposure when upgrading.

The [MCP authorization specification](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization)
defines resource metadata and challenges. The [HTTP specification](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http)
covers origins and request lifetimes. The [integration tests](tests/test_wire_auth.py)
use synthetic identities and a local test verifier. Never deploy that fixture.

## Reporting

Send a private report to the maintainer using the repository's security
advisory feature when available. Include affected versions, transport,
a minimal synthetic example and expected behavior. Keep sensitive data
out of public issues. The latest 0.1.x release is the supported line.
