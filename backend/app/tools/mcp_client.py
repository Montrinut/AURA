"""Local MCP stdio lifecycle for AURA's opt-in protocol fixture."""

import asyncio
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from anyio import fail_after
from mcp import ClientSession, StdioServerParameters, stdio_client, types
from mcp.shared.exceptions import MCPError, RequestTimeoutError
from pydantic import BaseModel, ConfigDict, ValidationError

from app.config import McpSettings

FIXTURE_TOOL = "aura_fixture_echo_v1"
_BACKEND = Path(__file__).resolve().parents[2]
_MAX_TOOLS = 16

McpStatus = Literal[
    "not_configured", "ready", "unsupported", "unavailable", "timeout",
    "denied", "invalid_result",
]


class FixtureInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    value: Literal["ping", "pong"]


class FixtureOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    echoed: Literal["ping", "pong"]


@dataclass(frozen=True)
class McpReply:
    status: McpStatus
    output: FixtureOutput | None = None


def _parameters() -> StdioServerParameters:
    return StdioServerParameters(
        command=str(Path(sys.executable).absolute()),
        args=["-E", "-s", "-m", "app.tools.mcp_fixture"],
        cwd=_BACKEND,
        encoding_error_handler="strict",
    )


class McpClient:
    def __init__(self, settings: McpSettings) -> None:
        self._settings = settings

    @property
    def enabled(self) -> bool:
        return self._settings.fixture_enabled

    async def health(self) -> McpStatus:
        return (await self._exchange(None, None)).status

    async def run_fixture(
        self, arguments: FixtureInput, *, authorize: Callable[[], bool]
    ) -> McpReply:
        return await self._exchange(arguments, authorize)

    async def _exchange(
        self, arguments: FixtureInput | None, authorize: Callable[[], bool] | None
    ) -> McpReply:
        if not self.enabled:
            return McpReply("not_configured")

        try:
            with (
                open(os.devnull, "w", encoding="utf-8") as errlog,
                fail_after(self._settings.timeout_seconds),
            ):
                async with stdio_client(_parameters(), errlog=errlog) as (reader, writer):
                    async with ClientSession(reader, writer, validate_tool_results=False) as session:
                        await session.initialize()
                        catalog = await session.list_tools()
                        candidates = [tool for tool in catalog.tools if tool.name == FIXTURE_TOOL]
                        if (
                            catalog.next_cursor is not None
                            or len(catalog.tools) > _MAX_TOOLS
                            or len(candidates) != 1
                            or candidates[0].input_schema != FixtureInput.model_json_schema()
                            or candidates[0].output_schema != FixtureOutput.model_json_schema()
                        ):
                            return McpReply("unsupported")
                        if arguments is None:
                            return McpReply("ready")
                        if authorize is None or not authorize():
                            return McpReply("denied")
                        result = await session.call_tool(FIXTURE_TOOL, arguments.model_dump())
                        if (
                            not isinstance(result, types.CallToolResult)
                            or result.is_error
                            or result.result_type != "complete"
                        ):
                            return McpReply("unavailable")
                        if result.content:
                            return McpReply("invalid_result")
                        try:
                            output = FixtureOutput.model_validate(result.structured_content)
                        except ValidationError:
                            return McpReply("invalid_result")
                        if output.echoed != arguments.value:
                            return McpReply("invalid_result")
                        return McpReply("ready", output)
        except (TimeoutError, RequestTimeoutError):
            return McpReply("timeout")
        except (OSError, MCPError, RuntimeError, ExceptionGroup):
            return McpReply("unavailable")


if __name__ == "__main__":
    status = asyncio.run(McpClient(McpSettings(fixture_enabled=True)).health())
    print(status)
    raise SystemExit(0 if status == "ready" else 1)
