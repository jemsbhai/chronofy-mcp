# Contributing

Use CPython 3.11 or 3.12 with uv 0.13.15. The official MCP 2.4.1
SDK requires Python 3.11 or newer. Chronofy 0.2.0 requires NumPy
`>=1.26,<2`. We target the overlapping CPython versions with NumPy
1.26.4 wheels. Keep both direct pins until a separate compatibility
review. The lock pins development and transitive packages. Recreate
it intentionally with `uv lock` when changing dependencies.

## Local checks

```sh
uv sync --locked --python 3.12
uv pip check
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy
uv run --locked pytest -q
```

Repeat with 3.11. Tests start local subprocesses and ephemeral loopback
listeners. They use synthetic records and fake credentials. No external
identity service, model or database is needed. The CI matrix is enabled
on public repositories only. It has read-only permissions and does not
deploy or publish anything.

Update the examples, tests and reference when changing an input, output
or reason. Generate the discovery snapshot with
`uv run --locked python scripts/schemas.py > docs/schemas.json`.
Check documentation links and the [Registry metadata](docs/registry.md).
Use synthetic fixtures without private text, keys, data or local paths.
Keep public contributions small enough to review. Report sensitive issues
[privately](SECURITY.md).

## Verify a release candidate

Start from a clean checkout with an empty `dist` directory. The frozen
development environment supplies the build backend. The default build
makes the wheel from the source distribution.

```sh
uv run --locked python -m build --no-isolation
uv run --locked twine check --strict dist/*.whl dist/*.tar.gz
uv run --locked python scripts/manifest.py dist
uv run --locked python scripts/test_distributions.py dist
```

The first script compares archive members with the checkout, checks the
PyPI description and writes `SHA256SUMS` plus a per-file `FILES.json`.
The second creates two temporary environments outside the source tree.
It installs each archive with its declared dependencies, runs a client,
adds pytest and runs the full tests. It requires uv and access to a
package index or populated cache. Repeat the build on the same locked
toolchain in a different directory and compare both hashes. Investigate
any difference before distributing the files.

## Version policy

Chronofy MCP has an independent version. Patch releases preserve the
wire contract. Before 1.0, a minor release can introduce incompatible
policy, schema or transport changes with migration notes. Changes to
Chronofy or MCP SDK pins require rechecking all negotiated protocol
revisions and both runtimes.

Before any public release, review the exact commit, archive manifests,
dependencies and license. Obtain independent review and authorization.
Recheck package availability, publish only the approved artifacts and
compare PyPI's digests against the local hashes. Verify a clean installation
from the index. The [Registry listing](docs/registry.md) is a separate step.
