"""Print the same portable tool definitions used by discovery."""

from chronofy_mcp.server import catalog

print(catalog().model_dump_json(by_alias=True, exclude_unset=True, indent=2))
