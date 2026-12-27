# Chronofy MCP

<!-- mcp-name: io.github.jemsbhai/chronofy-mcp -->

**Which sources could the assistant have used at 17:59 to answer a question
about 19:00?** Chronofy MCP checks that each record was available by a cutoff
and applied to the time in question. It then scores the records that passed.

This is an independently versioned, read-only MCP server for
[Chronofy 0.2.0](https://pypi.org/project/chronofy/0.2.0/). Supply version
IDs, timestamps and a policy. Keep documents, access control and retrieval
in your own application. All five tools work offline without an LLM, a
database or API keys. There is no hosted service.

## Run your first check

Use CPython **3.11 or 3.12**. From the repository root or unpacked source
distribution, create an isolated environment. Installation downloads dependencies.

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install .
chronofy-mcp --version
python examples/client.py
python examples/client.py examples/rank_evidence.json
```

On Windows, use `py -3.12 -m venv .venv` and activate with
`.venv\Scripts\Activate.ps1` in PowerShell. For a separately supplied
wheel, replace the install command with
`python -m pip install chronofy_mcp-0.1.0-py3-none-any.whl`. The example
files live in the source distribution and repository.

The [example client](https://github.com/jemsbhai/chronofy-mcp/blob/main/examples/client.py)
uses the official Python SDK. It starts and stops a stdio subprocess for
you. Running it without a file lists the five tools. The second call
sends a batch of five queue readings. Look for this part of the result.

```json
{"ranked_ids": ["west-1800", "west-1755"]}
```

The newest reading scores 0.8. The second scores exactly 0.5 and meets
the threshold. An older reading scores 0.25. The other two fail the
publication or withdrawal checks and receive no score. Inspect the full
`results` array to see why.

## Connect a host

For hosts that use a `mcpServers` launch map, put the installed executable
on the host's PATH or replace the command with its absolute path.

```json
{
  "mcpServers": {
    "chronofy": {
      "command": "chronofy-mcp",
      "args": ["--transport", "stdio"]
    }
  }
}
```

The map is a host convention. MCP defines the wire protocol. If a host
asks for a URL, start `chronofy-mcp --transport streamable-http --response sse`
and use `http://127.0.0.1:8000/mcp` on the same machine. The
[transport guide](https://github.com/jemsbhai/chronofy-mcp/blob/main/docs/transports.md)
covers JSON, progress over SSE, and optional legacy HTTP+SSE. The CLI
is for trusted local use. Read the [security guide](https://github.com/jemsbhai/chronofy-mcp/blob/main/SECURITY.md)
before considering a shared service.

## What to ask

| Tool | Question | Decision field |
| --- | --- | --- |
| `validate_as_of` | What was known at the cutoff and applicable at the target? | `eligible` |
| `rank_evidence` | Which accepted versions score highest? | `ranked_ids` |
| `verify_reasoning_trace` | Do all groups of cited records pass the temporal policy? | `satisfied` |
| `recommend_refresh` | Which eligible records fall below the threshold? | `refresh_ids` |
| `explain_validity` | Which checks passed, and how was age calculated? | `explanations` |

Use explicit `as_of` and `valid_at` instants, including offsets. Choose a
time to live or a half-life in seconds. A hard exclusion gives `score: null`.
An expired but eligible observation can have `score: 0`. Only eligible
records scoring at least the positive threshold are accepted. These are
checks on supplied metadata. A pass cannot establish factual truth.

## Learn and integrate

- [Primer and glossary](https://github.com/jemsbhai/chronofy-mcp/blob/main/docs/concepts.md) explains the two clocks with an observatory timetable.
- [Four worked workflows](https://github.com/jemsbhai/chronofy-mcp/blob/main/docs/workflows.md) replay a correction and withdrawal, rank a batch, plan a refresh and check citations.
- [Tool reference](https://github.com/jemsbhai/chronofy-mcp/blob/main/docs/tools.md) documents every field, reason and limit. [Machine-readable schemas](https://github.com/jemsbhai/chronofy-mcp/blob/main/docs/schemas.json) come from discovery.
- [Transports and troubleshooting](https://github.com/jemsbhai/chronofy-mcp/blob/main/docs/transports.md) includes commands for each local mode and a migration guide.
- [Contributing](https://github.com/jemsbhai/chronofy-mcp/blob/main/CONTRIBUTING.md) covers reproducible builds, testing and release checks. See also the [changelog](https://github.com/jemsbhai/chronofy-mcp/blob/main/CHANGELOG.md) and [Registry guide](https://github.com/jemsbhai/chronofy-mcp/blob/main/docs/registry.md).

MIT licensed. Chronofy MCP 0.1.0 has its own versions and release cycle.
