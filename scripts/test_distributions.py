"""Install each distribution into a new environment outside the source tree."""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def verify(archive: Path) -> None:
    print(f"Testing {archive.name} on {sys.version.split()[0]}", flush=True)
    with tempfile.TemporaryDirectory(prefix="chronofy-check-") as workspace:
        temp = Path(workspace)
        venv = temp / "env"
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV")
        }
        bindir = venv / ("Scripts" if os.name == "nt" else "bin")
        python = str(bindir / ("python.exe" if os.name == "nt" else "python"))
        env["PATH"] = str(bindir) + os.pathsep + env["PATH"]
        env["PYTHONNOUSERSITE"] = "1"

        def run(*cmd: str) -> None:
            subprocess.run(cmd, cwd=temp, env=env, check=True)

        run("uv", "venv", "--python", sys.executable, str(venv))
        run("uv", "pip", "install", "--python", python, str(archive))
        run("uv", "pip", "check", "--python", python)
        run(
            python,
            "-I",
            "-c",
            "import chronofy_mcp, pathlib, sys; "
            "assert pathlib.Path(chronofy_mcp.__file__).is_relative_to(sys.prefix); "
            "print(chronofy_mcp.__version__)",
        )
        run("chronofy-mcp", "--version")
        for directory in ("examples", "tests", "docs"):
            shutil.copytree(
                ROOT / directory, temp / directory, ignore=shutil.ignore_patterns("__pycache__")
            )
        for name in ("README.md", "pyproject.toml", "server.json"):
            shutil.copyfile(ROOT / name, temp / name)
        run(python, "examples/client.py", "examples/rank_evidence.json")
        run("uv", "pip", "install", "--python", python, "pytest>=9,<10")
        run(python, "-I", "-m", "pytest", "-q", "tests")


if __name__ == "__main__":
    folder = Path(sys.argv[1]).resolve()
    for pattern in ("*.whl", "*.tar.gz"):
        (archive,) = folder.glob(pattern)
        verify(archive)
