"""Synthetic MCP server for verifying AURA's stdio path without project data."""

import asyncio

from mcp import types
from mcp.server import Server
from mcp.server.context import ServerRequestContext
from mcp.server.stdio import stdio_server

from app.tools.mcp_client import FIXTURE_TOOL, FixtureInput, FixtureOutput


async def list_tools(
    _: ServerRequestContext[object], params: types.PaginatedRequestParams | None
) -> types.ListToolsResult:
    return types.ListToolsResult(tools=[
        types.Tool(
            name=FIXTURE_TOOL,
            input_schema=FixtureInput.model_json_schema(),
            output_schema=FixtureOutput.model_json_schema(),
        ),
    ])


async def echo(
    _: ServerRequestContext[object], params: types.CallToolRequestParams
) -> types.CallToolResult:
    if params.name != FIXTURE_TOOL:
        return types.CallToolResult(content=[], is_error=True)
    arguments = FixtureInput.model_validate(params.arguments)
    return types.CallToolResult(
        content=[], structured_content=FixtureOutput(echoed=arguments.value).model_dump()
    )


async def serve(server: Server[object]) -> None:
    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(serve(Server("aura-mcp-fixture", on_list_tools=list_tools, on_call_tool=echo)))
