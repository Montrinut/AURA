"""Fault injection for the MCP stdio integration tests."""

import asyncio
import sys
from pathlib import Path

from mcp import types
from mcp.server import Server
from mcp.server.context import ServerRequestContext

from app.tools import mcp_fixture

MODE = sys.argv[2]
CALLED = Path(sys.argv[3])


async def list_tools(
    ctx: ServerRequestContext[object], params: types.PaginatedRequestParams | None
) -> types.ListToolsResult:
    listing = await mcp_fixture.list_tools(ctx, params)
    if MODE == "changed-input":
        listing.tools[0].input_schema["additionalProperties"] = True
    elif MODE == "changed-output":
        listing.tools[0].output_schema = {"type": "object"}
    elif MODE == "unknown-tool":
        listing.tools[0].name = "unregistered_echo"
    elif MODE == "paginated":
        listing.next_cursor = "more"
    return listing


async def call_tool(
    ctx: ServerRequestContext[object], params: types.CallToolRequestParams
) -> types.CallToolResult:
    CALLED.touch()
    if MODE == "slow":
        await asyncio.sleep(30)
    if MODE == "failure":
        return types.CallToolResult(content=[], is_error=True)
    if MODE == "bad-result":
        return types.CallToolResult(content=[], structured_content={"echoed": "unexpected"})
    if MODE == "unstructured":
        return types.CallToolResult(
            content=[types.TextContent(type="text", text="unexpected")],
            structured_content={"echoed": "ping"},
        )
    return await mcp_fixture.echo(ctx, params)


asyncio.run(mcp_fixture.serve(Server(
    "aura-mcp-test", on_list_tools=list_tools, on_call_tool=call_tool
)))
