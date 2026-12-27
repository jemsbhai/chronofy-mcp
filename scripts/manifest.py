"""Check archive allowlists and write external, deterministic SHA-256 manifests."""

import hashlib
import json
import sys
import tarfile
import tomllib
import zipfile
from email.parser import BytesParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
NAME = f"chronofy_mcp-{VERSION}"
INFO = NAME + ".dist-info/"
MARKER = "<!-- mcp-name: io.github.jemsbhai/chronofy-mcp -->"


def digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def sources(directory: str, suffixes: set[str]) -> dict[str, bytes]:
    return {
        p.relative_to(ROOT).as_posix(): p.read_bytes()
        for p in (ROOT / directory).iterdir()
        if p.is_file() and p.suffix in suffixes
    }


def check(archive: Path) -> dict[str, str]:
    package = sources("src/chronofy_mcp", {".py", ".typed"})
    if archive.suffix == ".whl":
        with zipfile.ZipFile(archive) as wheel:
            members = {key: wheel.read(key) for key in wheel.namelist()}
            if len(members) != len(wheel.namelist()):
                raise ValueError("duplicate wheel members")
        expected = {key.removeprefix("src/"): data for key, data in package.items()}
        expected[INFO + "licenses/LICENSE"] = (ROOT / "LICENSE").read_bytes()
        metadata = INFO + "METADATA"
        extra = {INFO + name for name in ("METADATA", "RECORD", "WHEEL", "entry_points.txt")}
    else:
        with tarfile.open(archive) as sdist:
            members = {}
            for item in sdist.getmembers():
                if not item.isfile() or not item.name.startswith(NAME + "/"):
                    raise ValueError(f"unexpected tar entry {item.name}")
                file = sdist.extractfile(item)
                key = item.name.removeprefix(NAME + "/")
                if file is None or key in members:
                    raise ValueError("unreadable or duplicate source member")
                members[key] = file.read()
        expected = package
        for path in (
            ".gitignore",
            "CHANGELOG.md",
            "CONTRIBUTING.md",
            "LICENSE",
            "README.md",
            "SECURITY.md",
            "server.json",
            "pyproject.toml",
            "uv.lock",
        ):
            expected[path] = (ROOT / path).read_bytes()
        for directory, suffixes in (
            ("examples", {".py", ".json"}),
            ("docs", {".json", ".md"}),
            ("scripts", {".py"}),
            ("tests", {".py"}),
        ):
            expected.update(sources(directory, suffixes))
        metadata = "PKG-INFO"
        extra = {metadata}
    difference = set(members) ^ (set(expected) | extra)
    if difference:
        raise ValueError(f"unexpected archive contents {sorted(difference)}")
    for key, data in expected.items():
        if members[key] != data:
            raise ValueError(f"archive differs from source at {key}")
    info = BytesParser().parsebytes(members[metadata])
    if (
        info["Version"] != VERSION
        or info["Name"] != "chronofy-mcp"
        or MARKER not in info.get_payload()
    ):
        raise ValueError("invalid metadata or missing Registry ownership marker")
    return {key: digest(data) for key, data in sorted(members.items())}


def main() -> None:
    folder = Path(sys.argv[1])
    hashes = []
    manifest = {}
    for name in (NAME + "-py3-none-any.whl", NAME + ".tar.gz"):
        archive = folder / name
        manifest[name] = check(archive)
        hashes.append(f"{digest(archive.read_bytes())}  {name}\n")
    (folder / "SHA256SUMS").write_text("".join(hashes), encoding="ascii")
    (folder / "FILES.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print("".join(hashes), end="")


if __name__ == "__main__":
    main()
