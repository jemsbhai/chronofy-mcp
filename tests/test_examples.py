"""Execute client examples from the documentation using the installed package."""

import asyncio
import json
import os
import re
import shlex
import socket
import subprocess
import sys
import sysconfig
import time
import tomllib
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters

from chronofy_mcp import __version__
from chronofy_mcp.engine import TOOLS
from chronofy_mcp.server import catalog

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
TRANSPORTS = (ROOT / "docs/transports.md").read_text(encoding="utf-8")
WORKFLOWS = (ROOT / "docs/workflows.md").read_text(encoding="utf-8")
SCRIPTS = sysconfig.get_path("scripts")


def command(line: str) -> list[str]:
    executable, *args = shlex.split(line)
    if executable == "python":
        return [sys.executable, *args]
    assert executable == "chronofy-mcp"
    return [str(Path(SCRIPTS) / executable), *args]


def demo(line: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command(line), capture_output=True, cwd=ROOT, timeout=45, check=True, text=True
    )


def test_versions_and_registry_metadata() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    manifest = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
    (package,) = manifest["packages"]
    assert "remotes" not in manifest
    assert manifest["name"] == "io.github.jemsbhai/chronofy-mcp"
    assert f"<!-- mcp-name: {manifest['name']} -->" in README.splitlines()
    assert project["version"] == __version__ == manifest["version"] == package["version"]
    assert package["identifier"] == "chronofy-mcp" and package["registryType"] == "pypi"
    assert package["transport"] == {"type": "stdio"}
    assert demo("chronofy-mcp --version").stdout.strip() == f"chronofy-mcp {__version__}"


def test_docs_match_discovery() -> None:
    stored = json.loads((ROOT / "docs/schemas.json").read_text(encoding="utf-8"))
    assert stored == catalog().model_dump(by_alias=True, exclude_unset=True, mode="json")


def test_readme_host_launch_map() -> None:
    config = json.loads(re.findall(r"```json\n(.*?)\n```", README, re.S)[1])
    item = config["mcpServers"]["chronofy"]
    assert item == {"command": "chronofy-mcp", "args": ["--transport", "stdio"]}

    async def discover() -> None:
        settings = StdioServerParameters(
            command=item["command"],
            args=item["args"],
            env={"PATH": SCRIPTS + os.pathsep + os.environ.get("PATH", "")},
        )
        async with asyncio.timeout(20), Client(settings) as client:
            tools = (await client.list_tools()).tools
            assert {t.name for t in tools} == set(TOOLS)

    asyncio.run(discover())


def test_literal_reference_example() -> None:
    reference = (ROOT / "docs/tools.md").read_text(encoding="utf-8")
    body, expected = [json.loads(s) for s in re.findall(r"```json\n(.*?)\n```", reference, re.S)]
    model, _, run, _ = TOOLS[body["name"]]
    result = run(model.model_validate(body["arguments"])).model_dump(mode="json")
    assert result["results"] == [expected]


def test_list_and_rank() -> None:
    assert set(json.loads(demo("python examples/client.py").stdout)) == set(TOOLS)
    result = json.loads(demo("python examples/client.py examples/rank_evidence.json").stdout)
    expected = json.loads(re.findall(r"```json\n(.*?)\n```", README, re.S)[0])
    assert result["ranked_ids"] == expected["ranked_ids"]


@pytest.mark.parametrize("line", re.findall(r"^python examples/client.py .*", WORKFLOWS, re.M))
def test_workflow_examples(line: str) -> None:
    text = demo(line).stdout
    for path in shlex.split(line)[2:]:
        output, end = json.JSONDecoder().raw_decode(text.lstrip())
        text = text.lstrip()[end:]
        request = json.loads((ROOT / path).read_text(encoding="utf-8"))
        model, _, run, _ = TOOLS[request["name"]]
        assert output == run(model.model_validate(request["arguments"])).model_dump(mode="json")
    assert not text.strip()


@pytest.mark.parametrize("port", ["8000", "8001", "8002"])
def test_documented_http_clients(port: str) -> None:
    # Substitute an unused port to allow simultaneous suites on the same runner.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        chosen = sock.getsockname()[1]
    lines = [
        line.replace(port, str(chosen))
        for line in TRANSPORTS.splitlines()
        if line.endswith(f"--port {port}") or f"--port {port} examples/" in line
    ]
    server, client = lines
    with subprocess.Popen(command(server), cwd=ROOT) as proc:
        try:
            deadline = time.monotonic() + 20
            while True:
                assert proc.poll() is None and time.monotonic() < deadline
                try:
                    with socket.create_connection(("127.0.0.1", chosen), 0.2):
                        break
                except OSError:
                    time.sleep(0.05)
            completed = demo(client)
            output = json.loads(completed.stdout)
            assert output["chronofy_version"] == "0.2.0"
            if port == "8001":
                assert "Completed 1" in completed.stderr
                assert output["ranked_ids"] == ["west-1800", "west-1755"]
            if port == "8002":
                assert output["refresh_ids"] == ["west-1750"]
        finally:
            proc.terminate()
            try:
                proc.wait(8)
            except subprocess.TimeoutExpired:
                proc.kill()
                raise
