"""Validate local metadata against a downloaded copy of the official schema."""

import json
import sys
import tomllib
from pathlib import Path

import jsonschema

root = Path(__file__).resolve().parents[1]
schema = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
entry = json.loads((root / "server.json").read_text(encoding="utf-8"))
project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
readme = (root / "README.md").read_text(encoding="utf-8")
jsonschema.validate(entry, schema)
if not (
    schema["$id"] == entry["$schema"]
    and entry["name"] == "io.github.jemsbhai/chronofy-mcp"
    and f"<!-- mcp-name: {entry['name']} -->" in readme.splitlines()
    and entry["version"] == project["version"]
    and entry["repository"]["url"] == project["urls"]["Repository"]
    and "remotes" not in entry
    and entry["packages"]
    == [
        {
            "registryType": "pypi",
            "identifier": project["name"],
            "version": project["version"],
            "transport": {"type": "stdio"},
        }
    ]
):
    raise SystemExit("Registry and project metadata disagree")
print("Registry metadata, project and README agree")
