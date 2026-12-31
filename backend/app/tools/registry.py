"""Dispatch registered local tools only after checking the exact scope."""

from functools import partial
from hashlib import sha256
from pathlib import Path
from uuid import UUID

from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.config import McpSettings
from app.projects import ProjectUnavailableError
from app.schemas.plan import PlanTool
from app.security.approvals import ApprovalService
from app.security.paths import UnsafePathError
from app.security.policy import MCP_FIXTURE_ACTION, MCP_FIXTURE_WORKER, ActionScope
from app.tools.downloads_controls import DownloadsControls, read_downloads_controls
from app.tools.mcp_client import FixtureInput, McpClient, McpReply, McpStatus
from app.tools.playwright_mcp import fixture_scope, verify_browser_fixture
from app.tools.project_files import ProjectFiles, list_project_files
from app.tools.system_status import SystemStatus, get_system_status

_ACTIONS = {
    PlanTool.SYSTEM_STATUS: "read",
    PlanTool.DOWNLOADS_CONTROLS: "read",
    PlanTool.LIST_PROJECT_FILES: "list",
}


class ToolNotRegisteredError(LookupError):
    """The proposed tool is not installed in the local registry."""


class ToolDeniedError(PermissionError):
    """The policy or project boundary does not authorize this call."""


class ToolRegistry:
    def __init__(
        self, engine: Engine, approvals: ApprovalService, mcp: McpSettings | None = None
    ) -> None:
        self._engine = engine
        self._approvals = approvals
        self._mcp = McpClient(mcp or McpSettings())

    async def mcp_health(self) -> McpStatus:
        return await self._mcp.health()

    def browser_fixture_scope(self, task_id: UUID, url: str) -> ActionScope:
        return fixture_scope(task_id, url)

    async def run_browser_fixture(
        self, url: str, *, task_id: UUID, lease_id: UUID, approval_id: UUID
    ) -> bool:
        return await verify_browser_fixture(
            self._approvals, url=url, task_id=task_id,
            lease_id=lease_id, approval_id=approval_id,
        )

    def mcp_fixture_scope(self, task_id: UUID, arguments: FixtureInput) -> ActionScope:
        if not self._mcp.enabled:
            raise ToolNotRegisteredError("The MCP fixture is disabled.")
        tool, action = MCP_FIXTURE_ACTION
        return ActionScope(
            task_id, tool, action, MCP_FIXTURE_WORKER,
            data=(sha256(arguments.model_dump_json().encode()).hexdigest(),),
        )

    async def run_mcp_fixture(
        self, arguments: FixtureInput, *, task_id: UUID, lease_id: UUID, approval_id: UUID
    ) -> McpReply:
        if not self._mcp.enabled:
            return McpReply("not_configured")
        scope = self.mcp_fixture_scope(task_id, arguments)
        return await self._mcp.run_fixture(
            arguments,
            authorize=partial(
                self._approvals.authorize, scope, lease_id=lease_id, approval_id=approval_id
            ),
        )

    @property
    def tools(self) -> frozenset[PlanTool]:
        return frozenset(_ACTIONS)

    def scope_for(
        self,
        name: str,
        *,
        task_id: UUID,
        project_id: UUID | None = None,
        relative_path: str | None = None,
    ) -> ActionScope:
        """Describe the exact registered operation for planning or execution."""
        try:
            tool = PlanTool(name)
            action = _ACTIONS[tool]
        except (ValueError, KeyError):
            raise ToolNotRegisteredError(
                "The requested local tool is not registered."
            ) from None

        if tool == PlanTool.LIST_PROJECT_FILES and relative_path is None:
            relative_path = "."
        return ActionScope(
            task_id=task_id,
            tool=tool,
            action=action,
            worker="local",
            project_id=project_id,
            files=() if relative_path is None else (relative_path,),
        )

    def run(
        self,
        name: str,
        *,
        task_id: UUID,
        lease_id: UUID,
        project_id: UUID | None = None,
        relative_path: str | None = None,
        expected_directory: Path | None = None,
    ) -> SystemStatus | ProjectFiles | DownloadsControls:
        """Run a read-only local tool using the current task lease."""
        scope = self.scope_for(
            name, task_id=task_id, project_id=project_id, relative_path=relative_path
        )
        if not self._approvals.authorize(scope, lease_id=lease_id):
            raise ToolDeniedError("The requested local tool scope is not authorized.")
        if scope.tool == PlanTool.SYSTEM_STATUS:
            return get_system_status()
        if scope.tool == PlanTool.DOWNLOADS_CONTROLS:
            return read_downloads_controls()

        if scope.project_id is None or not scope.files:
            raise ToolDeniedError("A project directory is required for listing files.")
        with Session(self._engine) as session:
            try:
                return list_project_files(
                    session, scope.project_id, scope.files[0], expected_directory=expected_directory
                )
            except (ProjectUnavailableError, UnsafePathError, OSError):
                raise ToolDeniedError(
                    "The requested project directory is unavailable."
                ) from None
