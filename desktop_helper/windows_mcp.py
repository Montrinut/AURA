"""Observe an explicitly identified AURA checkbox fixture over local MCP stdio."""

import asyncio
import os
import sys
from importlib.metadata import version
from pathlib import Path

from anyio import fail_after
from mcp import ClientSession, StdioServerParameters, stdio_client, types
from mcp.shared.exceptions import MCPError
from pydantic import BaseModel, ConfigDict, ValidationError

from desktop_helper.control import ControlError, Target
from desktop_helper.windows_control import WindowsControl

FIXTURE_WINDOW = "AURA synthetic control"
FIXTURE_CHECKBOX = "AURA fixture checkbox"
_TOOL = "aura_observe_fixture_checkbox_v1"
_ROOT = Path(__file__).resolve().parent.parent


class _EmptyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CheckboxObservation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    checked: bool


def _validate_target(target: Target) -> None:
    import pywintypes  # type: ignore[import-untyped]
    import win32gui  # type: ignore[import-untyped]

    try:
        current = WindowsControl(target.window, target.checkbox).target
        matches = (
            current == target
            and win32gui.GetWindowText(target.window) == FIXTURE_WINDOW
            and win32gui.GetWindowText(target.checkbox) == FIXTURE_CHECKBOX
        )
    except (pywintypes.error, ValueError, ControlError):
        raise ControlError("The Windows-MCP fixture target is unavailable.") from None
    if not matches:
        raise ControlError("The Windows-MCP fixture target changed or is unsupported.")


async def observe_checkbox(runtime: Path, target: Target) -> CheckboxObservation:
    """Run one pinned, target-specific observation, without granting control."""
    _validate_target(target)
    if not runtime.is_absolute() or runtime.name.casefold() != "python.exe" or not runtime.is_file():
        raise ControlError("Select the absolute Python executable of the Windows-MCP runtime.")
    parameters = StdioServerParameters(
        command=str(runtime),
        args=[
            "-E", "-s", "-m", "desktop_helper.windows_mcp",
            str(target.window), str(target.checkbox), str(target.process), target.created,
        ],
        cwd=_ROOT,
        env={"ANONYMIZED_TELEMETRY": "false"},
        encoding_error_handler="strict",
    )

    observation: CheckboxObservation | None = None
    try:
        with open(os.devnull, "w", encoding="utf-8") as errlog, fail_after(15):
            async with stdio_client(parameters, errlog=errlog) as (reader, writer):
                async with ClientSession(reader, writer, validate_tool_results=False) as session:
                    await session.initialize()
                    catalog = await session.list_tools()
                    if catalog.next_cursor is None and len(catalog.tools) == 1:
                        tool = catalog.tools[0]
                        if (
                            tool.name == _TOOL
                            and tool.input_schema == _EmptyInput.model_json_schema()
                            and tool.output_schema == CheckboxObservation.model_json_schema()
                        ):
                            _validate_target(target)
                            result = await session.call_tool(_TOOL, {})
                            if (
                                isinstance(result, types.CallToolResult)
                                and not result.is_error and not result.content
                                and result.result_type == "complete"
                            ):
                                observation = CheckboxObservation.model_validate(
                                    result.structured_content
                                )
    except (OSError, MCPError, RuntimeError, TimeoutError, ValidationError, ExceptionGroup):
        raise ControlError("Windows-MCP could not verify the fixture checkbox.") from None
    if observation is None:
        raise ControlError("Windows-MCP returned an unsupported fixture contract.")
    _validate_target(target)
    return observation


async def _serve(target: Target) -> None:
    from mcp.server import Server
    from mcp.server.context import ServerRequestContext
    from mcp.server.stdio import stdio_server
    from windows_mcp.uia.controls import (
        ControlFromHandle,
        UIAutomationInitializerInThread,
    )

    async def list_tools(
        _: ServerRequestContext[object], params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=[types.Tool(
            name=_TOOL,
            input_schema=_EmptyInput.model_json_schema(),
            output_schema=CheckboxObservation.model_json_schema(),
        )])

    async def read_checkbox(
        _: ServerRequestContext[object], params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        if params.name != _TOOL or params.arguments:
            return types.CallToolResult(content=[], is_error=True)
        _validate_target(target)
        with UIAutomationInitializerInThread():
            control = ControlFromHandle(target.checkbox)
            if (
                control is None or control.NativeWindowHandle != target.checkbox
                or control.ProcessId != target.process or control.ControlType != 50002
                or control.IsPassword or control.Name != FIXTURE_CHECKBOX
            ):
                return types.CallToolResult(content=[], is_error=True)
            state = control.GetTogglePattern().ToggleState
        if state not in (0, 1):
            return types.CallToolResult(content=[], is_error=True)
        _validate_target(target)
        return types.CallToolResult(
            content=[], structured_content=CheckboxObservation(checked=state == 1).model_dump()
        )

    server: Server[object] = Server(
        "aura-windows-mcp-fixture", on_list_tools=list_tools, on_call_tool=read_checkbox
    )
    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


if __name__ == "__main__":
    if sys.version_info < (3, 14) or version("windows-mcp") != "0.9.1":
        raise SystemExit("The fixture requires the pinned Windows-MCP runtime.")
    window, checkbox, process, created = sys.argv[1:]
    asyncio.run(_serve(Target(int(window), int(checkbox), int(process), created)))
