"""Dispatch registered local tools only after checking the exact scope."""

from uuid import UUID

from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.projects import ProjectUnavailableError
from app.schemas.plan import PlanTool
from app.security.approvals import ApprovalService
from app.security.paths import UnsafePathError
from app.security.policy import ActionScope
from app.tools.project_files import ProjectFiles, list_project_files
from app.tools.system_status import SystemStatus, get_system_status

_ACTIONS = {PlanTool.SYSTEM_STATUS: "read", PlanTool.LIST_PROJECT_FILES: "list"}


class ToolNotRegisteredError(LookupError):
    """The proposed tool is not installed in the local registry."""


class ToolDeniedError(PermissionError):
    """The policy or project boundary does not authorize this call."""


class ToolRegistry:
    def __init__(self, engine: Engine, approvals: ApprovalService) -> None:
        self._engine = engine
        self._approvals = approvals

    @property
    def tools(self) -> frozenset[PlanTool]:
        return frozenset(_ACTIONS)

    def run(
        self,
        name: str,
        *,
        task_id: UUID,
        lease_id: UUID,
        project_id: UUID | None = None,
        relative_path: str | None = None,
    ) -> SystemStatus | ProjectFiles:
        """Run a read-only local tool using the current task lease."""
        try:
            tool = PlanTool(name)
            action = _ACTIONS[tool]
        except (ValueError, KeyError):
            raise ToolNotRegisteredError(
                "The requested local tool is not registered."
            ) from None

        if tool == PlanTool.LIST_PROJECT_FILES and relative_path is None:
            relative_path = "."
        scope = ActionScope(
            task_id=task_id,
            tool=tool,
            action=action,
            worker="local",
            project_id=project_id,
            files=() if relative_path is None else (relative_path,),
        )
        if not self._approvals.authorize(scope, lease_id=lease_id):
            raise ToolDeniedError("The requested local tool scope is not authorized.")
        if tool == PlanTool.SYSTEM_STATUS:
            return get_system_status()

        if project_id is None or relative_path is None:
            raise ToolDeniedError("A project directory is required for listing files.")
        with Session(self._engine) as session:
            try:
                return list_project_files(session, project_id, relative_path)
            except (ProjectUnavailableError, UnsafePathError, OSError):
                raise ToolDeniedError(
                    "The requested project directory is unavailable."
                ) from None
