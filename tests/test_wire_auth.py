"""Protected Streamable HTTP on an ephemeral loopback port. No identity provider or real tokens."""

from __future__ import annotations

import asyncio
import socket
import threading
import time
from collections.abc import Iterator

import httpx2
import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.server.auth.provider import AccessToken

from chronofy_mcp.transport import Protection, http_app

ISSUER = "https://issuer.example.test/oauth"
RESOURCE = "https://service.example.test/mcp"
METADATA = "/.well-known/oauth-protected-resource/mcp"
CANARY = "synthetic-wire-test-92461-"
REQUEST = {
    "jsonrpc": "2.0",
    "id": 3,
    "method": "tools/list",
    "params": {
        "_meta": {
            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientInfo": {"name": "wire-test", "version": "1"},
            "io.modelcontextprotocol/clientCapabilities": {},
        }
    },
}


class FixtureVerifier:
    """Return controlled records to exercise claim checks downstream of a trusted verifier."""

    async def verify_token(self, token: str) -> AccessToken | None:
        if not token.startswith(CANARY):
            return None
        case = token.removeprefix(CANARY)
        if case == "throws":
            raise ValueError(f"synthetic failure {token}")
        baseline = AccessToken(
            token=token,
            client_id="wire-test",
            scopes=["chronofy:read"],
            expires_at=int(time.time()) + 120,
            resource=RESOURCE,
            claims={"iss": ISSUER},
        )
        return {
            "read": baseline,
            "wrong-token": baseline.model_copy(update={"token": "different"}),
            "wrong-issuer": baseline.model_copy(update={"claims": {"iss": RESOURCE}}),
            "no-issuer": baseline.model_copy(update={"claims": None}),
            "wrong-resource": baseline.model_copy(update={"resource": RESOURCE + "/other"}),
            "no-resource": baseline.model_copy(update={"resource": None}),
            "expired": baseline.model_copy(update={"expires_at": 0}),
            "no-expiry": baseline.model_copy(update={"expires_at": None}),
            "wrong-scope": baseline.model_copy(update={"scopes": ["chronofy:write"]}),
        }.get(case)


@pytest.fixture(scope="module")
def protected() -> Iterator[httpx2.Client]:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        app = http_app(port, protection=Protection(ISSUER, RESOURCE, FixtureVerifier()))
        server = uvicorn.Server(
            uvicorn.Config(app, log_config=None, access_log=False, proxy_headers=False, ws="none")
        )
        worker = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        worker.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started:
                if not worker.is_alive() or time.monotonic() > deadline:
                    pytest.fail("Protected server did not start")
                time.sleep(0.01)
            with httpx2.Client(
                base_url=f"http://127.0.0.1:{port}",
                headers={
                    "Accept": "application/json, text/event-stream",
                    "Mcp-Method": "tools/list",
                    "MCP-Protocol-Version": "2026-07-28",
                },
                trust_env=False,
            ) as client:
                yield client
        finally:
            server.should_exit = True
            worker.join(timeout=5)
            assert not worker.is_alive()


def test_metadata_and_challenge(protected: httpx2.Client) -> None:
    response = protected.post("/mcp", json=REQUEST)
    assert response.status_code == 401
    challenge = response.headers["WWW-Authenticate"]
    assert challenge.startswith("Bearer ") and "error=" not in challenge
    assert f'resource_metadata="https://service.example.test{METADATA}"' in challenge
    # Read the local route directly. Never follow the public URL published in metadata.
    metadata = protected.get(METADATA)
    assert metadata.status_code == 200
    assert metadata.json()["resource"] == RESOURCE
    assert metadata.json()["authorization_servers"] == [ISSUER]
    assert metadata.json()["scopes_supported"] == ["chronofy:read"]


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("read", 200),
        ("unknown", 401),
        ("wrong-token", 401),
        ("wrong-issuer", 401),
        ("no-issuer", 401),
        ("wrong-resource", 401),
        ("no-resource", 401),
        ("expired", 401),
        ("no-expiry", 401),
        ("throws", 401),
        ("wrong-scope", 403),
    ],
)
def test_bearer_checks(
    protected: httpx2.Client, case: str, expected: int, caplog: pytest.LogCaptureFixture
) -> None:
    response = protected.post(
        "/mcp", json=REQUEST, headers={"Authorization": f"Bearer {CANARY}{case}"}
    )
    assert response.status_code == expected
    assert CANARY not in response.text + str(response.headers) + caplog.text
    if expected == 200:
        assert "validate_as_of" in {t["name"] for t in response.json()["result"]["tools"]}
        # Authorization is per request even over a reused HTTP connection.
        assert protected.post("/mcp", json=REQUEST).status_code == 401
    else:
        assert "tools" not in response.json()
        challenge = response.headers["WWW-Authenticate"]
        assert "resource_metadata=" in challenge
        if expected == 401:
            assert 'error="invalid_token"' in challenge
        else:
            assert 'error="insufficient_scope"' in challenge
            assert 'scope="chronofy:read"' in challenge


def test_ambiguous_credentials(protected: httpx2.Client) -> None:
    bearer = ("Authorization", f"Bearer {CANARY}read")
    for other in (bearer, ("Cookie", "session=test"), ("Proxy-Authorization", "Basic test")):
        response = protected.post("/mcp", json=REQUEST, headers=[bearer, other])
        assert response.status_code == 403
        assert CANARY not in response.text + str(response.headers)
    assert protected.post("/mcp?access_token=unused", json=REQUEST).status_code == 403


def test_authorized_sdk_tool_call(
    protected: httpx2.Client, caplog: pytest.LogCaptureFixture
) -> None:
    async def run() -> None:
        url = str(protected.base_url.join("/mcp"))
        headers = {"Authorization": f"Bearer {CANARY}read"}
        async with (
            asyncio.timeout(10),
            httpx2.AsyncClient(headers=headers, trust_env=False) as http,
            Client(streamable_http_client(url, http_client=http)) as client,
        ):
            at = "2026-05-12T18:00:00Z"
            result = await client.call_tool(
                "rank_evidence",
                {
                    "as_of": at,
                    "valid_at": at,
                    "evidence": [
                        {
                            "id": "v1",
                            "source": "desk",
                            "observed_at": at,
                            "known_from": at,
                            "valid_from": at,
                        }
                    ],
                    "policy": {"curve": "ttl", "seconds": 300},
                },
            )
            assert result.structured_content and result.structured_content["ranked_ids"] == ["v1"]
            assert CANARY not in result.model_dump_json()

    asyncio.run(run())
    assert CANARY not in caplog.text
