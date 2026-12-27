# Optional MCP Registry listing

The [official Registry](https://modelcontextprotocol.io/registry/quickstart)
lists metadata for discovery. The Python distribution lives on PyPI.
`mcp-publisher` manages the Registry entry. It does not upload a wheel,
host a service or make a repository public.

The [manifest](../server.json) names `io.github.jemsbhai/chronofy-mcp`
and advertises the PyPI package's default stdio launcher. There is no
remote URL. The GitHub identity controls the namespace. The
[PyPI ownership rule](https://modelcontextprotocol.io/registry/package-types)
separately checks for `mcp-name: io.github.jemsbhai/chronofy-mcp` in the
distribution's README description. Preserve the comment on its own line.

## Before release, validate locally

Use a trusted local copy of the
[official schema](https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json)
matching the manifest's `$schema`. From the repository root in the
development environment, substitute the path to that file and run offline.

```sh
python scripts/registry.py /path/to/server.schema.json
```

This checks the schema, project, package, README and version locally.
It cannot reserve a name or prove ownership of an unpublished version.
Keep the manifest private during review. **`mcp-publisher validate` sends
the manifest to the Registry**, even without publishing a listing.

## After an approved public release

1. Verify the exact PyPI release, its two SHA-256 digests and the
   long description at the [PyPI metadata endpoint](https://pypi.org/pypi/chronofy-mcp/0.1.0/json).
   Test installation from PyPI in a fresh supported environment.
2. Recheck the [Registry entry](https://registry.modelcontextprotocol.io/v0.1/servers/io.github.jemsbhai%2Fchronofy-mcp/versions/latest).
   Stop if it conflicts with the intended namespace, source or version.
3. Only after authorization to disclose the manifest to the Registry,
   obtain the [official publisher](https://github.com/modelcontextprotocol/registry/releases)
   and verify its release checksum. For optional remote validation,
   run `mcp-publisher validate` from the repository root.
4. Only with separate authorization to list the server, use
   `mcp-publisher login github` as the namespace owner, review the final
   manifest, then run `mcp-publisher publish`. Keep device codes and tokens
   private and out of the repository. Log out on shared machines.
5. Read back the versioned entry and compare its name, package, transport,
   repository and version. Update both versions in the manifest for each
   subsequent release. No workflow publishes automatically.
