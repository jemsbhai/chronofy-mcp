"""Official SDK handlers shared by all three local transports."""

from typing import Any

import anyio
import mcp_types as types
from mcp import MCPError
from mcp.server import Server, ServerRequestContext
from pydantic import ValidationError

from . import __version__
from .engine import TOOLS
from .models import Evidence, Policy

_CATALOG = {
    name: types.Tool(
        name=name,
        description=description,
        input_schema=request.model_json_schema(),
        output_schema=response.model_json_schema(mode="serialization"),
        annotations=types.ToolAnnotations(
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    for name, (request, response, _, description) in TOOLS.items()
}
_FIELDS = (
    frozenset(Evidence.model_fields)
    | frozenset(Policy.model_fields)
    | frozenset(field for request, *_ in TOOLS.values() for field in request.model_fields)
)


def catalog() -> types.ListToolsResult:
    """A fresh copy protects subsequent discovery calls from local mutation."""
    return types.ListToolsResult(tools=[tool.model_copy(deep=True) for tool in _CATALOG.values()])


async def list_tools(
    ctx: ServerRequestContext[Any], params: types.PaginatedRequestParams | None
) -> types.ListToolsResult:
    if params is not None and params.cursor is not None:
        raise MCPError(code=types.INVALID_PARAMS, message="No more pages")
    return catalog()


def input_schema(name: str) -> dict[str, Any] | None:
    tool = _CATALOG.get(name)
    return tool.input_schema if tool else None


def _invalid(exc: ValidationError) -> types.CallToolResult:
    # Key names, custom messages and Pydantic context may all contain user data.
    issue = exc.errors(include_input=False, include_context=False, include_url=False)[0]
    path = (
        ".".join(str(key) for key in issue["loc"] if isinstance(key, int) or key in _FIELDS)
        or "arguments"
    )
    hint = {
        "extra_forbidden": "remove unknown fields",
        "missing": "supply the missing field",
        "too_long": "reduce the batch size",
        "too_short": "provide a non-empty list",
    }.get(issue["type"], "check the schema, timestamps, intervals and IDs")
    return types.CallToolResult(
        is_error=True, content=[types.TextContent(text=f"Invalid {path}. Please {hint}.")]
    )


async def call_tool(
    ctx: ServerRequestContext[Any], params: types.CallToolRequestParams
) -> types.CallToolResult:
    entry = TOOLS.get(params.name)
    if entry is None:
        raise MCPError(code=types.INVALID_PARAMS, message="Unknown tool")
    request, _, run, _ = entry
    await anyio.lowlevel.checkpoint()
    try:
        data = request.model_validate(params.arguments)
    except ValidationError as exc:
        return _invalid(exc)

    # All evaluation is bounded, synchronous and local. No detached worker can
    # continue to write state following a transport cancellation.
    try:
        result = run(data)
        text = result.model_dump_json()
        output = result.model_dump(mode="json")
    except Exception:
        raise MCPError(code=types.INTERNAL_ERROR, message="Evaluation failed") from None
    await anyio.lowlevel.checkpoint()
    # The SDK sends this only when the caller has opted in to progress.
    await ctx.session.report_progress(1, total=1)
    return types.CallToolResult(
        content=[types.TextContent(text=text)], structured_content=output, is_error=False
    )


def create_server() -> Server[Any]:
    """Construct an independent tools-only server with SDK version negotiation."""
    return Server(
        "chronofy-mcp",
        version=__version__,
        instructions=(
            "Use non-secret evidence IDs and explicit as_of and valid_at timestamps. "
            "Check hard eligibility before comparing scores. No claims are fetched or verified."
        ),
        on_list_tools=list_tools,
        on_call_tool=call_tool,
        get_tool_input_schema=input_schema,
    )
