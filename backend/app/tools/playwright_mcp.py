"""Approval-gated verification of a disposable, offline Playwright MCP fixture."""

import json
import os
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from anyio import fail_after
from mcp import ClientSession, StdioServerParameters, stdio_client, types
from mcp.shared.exceptions import MCPError

from app.security.approvals import ApprovalService
from app.security.policy import (
    BROWSER_FIXTURE_ACTION,
    BROWSER_FIXTURE_URLS,
    BROWSER_FIXTURE_WORKER,
    ActionScope,
    BrowserFixtureScope,
)
from app.workers.workflow_browser import _installed_executable

_FRONTEND = Path(__file__).resolve().parents[3] / "frontend"
_CLI = _FRONTEND / "node_modules" / "@playwright" / "mcp" / "cli.js"
_GUARD = _FRONTEND / "scripts" / "playwright-mcp-fixture.cjs"
_OBSERVATION_LIMIT = 8192
_TOOL_FIELDS = {
    "browser_navigate": {"url"},
    "browser_snapshot": set(),
    "browser_type": {"target", "text", "submit"},
    "browser_click": {"target"},
    "browser_close": set(),
}


class BrowserFixtureError(RuntimeError):
    """The approved synthetic browser action could not be verified."""


def fixture_scope(task_id: UUID, url: str) -> ActionScope:
    if url not in BROWSER_FIXTURE_URLS:
        raise BrowserFixtureError("The requested URL is outside the browser fixtures.")
    tool, action = BROWSER_FIXTURE_ACTION
    return ActionScope(
        task_id, tool, action, BROWSER_FIXTURE_WORKER,
        browser_fixture=BrowserFixtureScope(url),
    )


@asynccontextmanager
async def _session(
    url: str, scratch: Path, *, node: Path, edge: Path
) -> AsyncIterator[ClientSession]:
    config = scratch / "playwright-mcp.json"
    config.write_text(json.dumps({
        "browser": {
            "isolated": True,
            "launchOptions": {
                "channel": "msedge",
                "executablePath": str(edge),
                "headless": True,
                "chromiumSandbox": True,
            },
            "contextOptions": {
                "offline": True,
                "acceptDownloads": False,
                "serviceWorkers": "block",
            },
            "initPage": [str(_GUARD)],
        },
        "outputDir": str(scratch),
    }), encoding="utf-8")
    parameters = StdioServerParameters(
        command=str(node),
        args=[str(_CLI), "--config", str(config)],
        cwd=scratch,
        env={"AURA_MCP_FIXTURE_URL": url, "TEMP": str(scratch), "TMP": str(scratch)},
        encoding_error_handler="strict",
    )
    with open(os.devnull, "w", encoding="utf-8") as errlog:
        async with stdio_client(parameters, errlog=errlog) as (reader, writer):
            async with ClientSession(reader, writer, validate_tool_results=False) as session:
                await session.initialize()
                yield session


async def _catalog_matches(session: ClientSession) -> bool:
    catalog = await session.list_tools()
    if catalog.next_cursor is not None or len(catalog.tools) > 64:
        return False
    names = {tool.name: tool.input_schema for tool in catalog.tools}
    return len(names) == len(catalog.tools) and all(
        isinstance(properties := names.get(name, {}).get("properties"), dict)
        and fields <= properties.keys()
        for name, fields in _TOOL_FIELDS.items()
    )


async def _call(
    session: ClientSession, name: str, arguments: dict[str, object] | None = None
) -> str:
    result = await session.call_tool(name, arguments)
    if (
        not isinstance(result, types.CallToolResult) or result.is_error
        or result.result_type != "complete"
    ):
        raise BrowserFixtureError("Playwright MCP did not verify the fixture operation.")
    texts: list[str] = []
    remaining = _OBSERVATION_LIMIT
    for part in result.content:
        if not isinstance(part, types.TextContent) or len(part.text) > remaining:
            raise BrowserFixtureError("Playwright MCP returned an unsupported observation.")
        remaining -= len(part.text)
        texts.append(part.text)
    return "\n".join(texts)


async def _verify_form(session: ClientSession, url: str) -> bool:
    await _call(session, "browser_navigate", {"url": url})
    observation = await _call(session, "browser_snapshot")
    revision = _revision(observation, url)
    textbox = _element_ref(observation, 'textbox "Fixture input"')
    if revision is None or textbox is None or "Fixture pending" not in observation:
        return False
    await _call(session, "browser_type", {
        "target": textbox, "text": "aura-fixture-value", "submit": False,
    })
    typed = await _call(session, "browser_snapshot")
    typed_revision = _revision(typed, url)
    button = _element_ref(typed, 'button "Verify fixture"')
    if typed_revision is None or typed_revision == revision or button is None:
        return False
    await _call(session, "browser_click", {"target": button})
    result = await _call(session, "browser_snapshot")
    final_revision = _revision(result, url)
    return (
        final_revision is not None and final_revision != typed_revision
        and "AURA fixture form verified" in result
    )


def _revision(observation: str, url: str) -> str | None:
    lines = observation.splitlines()
    if f"- Page URL: {url}" not in lines or "- Page Title: AURA browser fixture" not in lines:
        return None
    revisions = re.findall(r"^### Snapshot (r\d+)$", observation, re.MULTILINE)
    return revisions[0] if len(revisions) == 1 else None


def _element_ref(observation: str, label: str) -> str | None:
    refs = re.findall(
        rf"^\s*- {re.escape(label)}(?: \[active\])? \[ref=(e\d+)\](?=$|:)",
        observation, re.MULTILINE,
    )
    return refs[0] if len(refs) == 1 else None


async def verify_browser_fixture(
    approvals: ApprovalService, *, url: str, task_id: UUID, lease_id: UUID, approval_id: UUID
) -> bool:
    scope = fixture_scope(task_id, url)
    node = _installed_executable("ProgramFiles", "nodejs/node.exe")
    edge_path = "Microsoft/Edge/Application/msedge.exe"
    edge = _installed_executable("ProgramFiles(x86)", edge_path) or _installed_executable(
        "ProgramFiles", edge_path
    )
    if node is None or edge is None or not _CLI.is_file():
        return False
    try:
        with TemporaryDirectory(prefix="aura-playwright-mcp-") as directory, fail_after(25):
            async with _session(url, Path(directory), node=node, edge=edge) as session:
                if not await _catalog_matches(session):
                    return False
                if not approvals.authorize(scope, lease_id=lease_id, approval_id=approval_id):
                    return False
                verified = await _verify_form(session, url)
                await _call(session, "browser_close")
                return verified
    except (OSError, MCPError, RuntimeError, TimeoutError, ExceptionGroup):
        return False
