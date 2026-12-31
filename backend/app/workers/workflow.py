"""Run the versioned project, browser and Downloads workflow under one lease."""

import asyncio
import json
import re
from collections.abc import Mapping
from pathlib import Path
from time import monotonic
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.db.engine import sqlite_write_session
from app.db.models import Approval, Task, TaskEvent, TaskStep
from app.execution.state_machine import TaskState
from app.projects import ProjectUnavailableError, resolve_project_directory
from app.security.approvals import ApprovalService, ApprovalStatus
from app.security.paths import UnsafePathError
from app.security.policy import (
    EXPLORER_WORKER,
    WORKFLOW_PROFILE,
    WORKFLOW_STEPS,
    WORKFLOW_WORKER,
    ActionScope,
    ExplorerScope,
    WorkflowScope,
)
from app.tools.project_files import ProjectFiles
from app.tools.registry import ToolDeniedError, ToolRegistry
from app.workers.base import (
    EventSink,
    ResultStatus,
    WorkerHealth,
    WorkerRequest,
    WorkerResult,
)
from app.workers.explorer import ExplorerWorker
from app.workers.workflow_browser import verify_browser

_REQUEST = re.compile(
    r"(?P<command>run downloads workflow|rerun verified downloads workflow|"
    r"รันเวิร์กโฟลว์ downloads|รันเวิร์กโฟลว์ downloads ที่ยืนยันแล้ว)"
    r"(?:(?:\s+for\s+|\s*ของ\s*)(?P<project>[^\r\n]{1,160}))?",
    re.IGNORECASE,
)


class WorkflowUnavailable(RuntimeError):
    """The workflow no longer has its exact scope or lease."""


def workflow_request(message: str) -> re.Match[str] | None:
    return _REQUEST.fullmatch(message.strip())


def workflow_scope(task: UUID, project: UUID, root: str) -> ActionScope:
    return ActionScope(
        task,
        EXPLORER_WORKER,
        "open_downloads",
        WORKFLOW_WORKER,
        project_id=project,
        explorer=ExplorerScope(None),
        workflow=WorkflowScope(root),
    )


def has_verified_skill(session: Session, project_id: UUID) -> bool:
    return (
        session.scalar(
            select(Task.id)
            .join(TaskStep)
            .where(
                Task.project_id == project_id,
                Task.requested_worker == WORKFLOW_WORKER,
                Task.state == TaskState.SUCCEEDED,
                TaskStep.ordinal == len(WORKFLOW_STEPS) - 1,
                TaskStep.instruction == WORKFLOW_PROFILE,
                TaskStep.state == TaskState.SUCCEEDED,
            )
            .limit(1)
        )
        is not None
    )


class VerifiedWorkflowWorker:
    name = WORKFLOW_WORKER
    is_mock = False

    def __init__(
        self,
        engine: Engine,
        data_dir: Path,
        tools: ToolRegistry,
        approvals: ApprovalService,
        explorer: ExplorerWorker,
    ) -> None:
        self._engine = engine
        self._data_dir = data_dir
        self._tools = tools
        self._approvals = approvals
        self._explorer = explorer

    async def health(self) -> WorkerHealth:
        return WorkerHealth.UNKNOWN

    async def cancel(self, task_id: UUID) -> None:
        await self._explorer.cancel(task_id)

    def _leased_task(self, session: Session, request: WorkerRequest) -> Task:
        task = session.get(Task, request.task_id)
        if (
            task is None
            or task.requested_worker != WORKFLOW_WORKER
            or task.state != TaskState.RUNNING
            or task.lease_pool != "local"
            or request.lease_id is None
            or task.lease_id != request.lease_id
            or task.lease_expires_at is None
            or task.lease_expires_at <= self._approvals.now()
        ):
            raise WorkflowUnavailable("The workflow no longer owns the task lease.")
        return task

    def _load(self, request: WorkerRequest) -> tuple[UUID, ActionScope]:
        with Session(self._engine) as session:
            task = self._leased_task(session, request)
            row = session.scalar(
                select(Approval).where(
                    Approval.task_id == task.id,
                    Approval.status == ApprovalStatus.APPROVED,
                    Approval.expires_at > self._approvals.now(),
                )
            )
            if row is None or task.project_id is None:
                raise WorkflowUnavailable("The workflow approval is unavailable.")
            root = resolve_project_directory(
                session, project_id=task.project_id, relative_path="."
            )
            scope = workflow_scope(task.id, task.project_id, str(root))
            if scope.payload() != row.scope_json:
                raise WorkflowUnavailable("The approved workflow scope changed.")
            return row.id, scope

    def _record_step(
        self,
        request: WorkerRequest,
        ordinal: int,
        state: TaskState,
        evidence: Mapping[str, object],
    ) -> None:
        with sqlite_write_session(self._engine) as session:
            task = self._leased_task(session, request)
            steps = list(
                session.scalars(
                    select(TaskStep)
                    .where(TaskStep.task_id == task.id)
                    .order_by(TaskStep.ordinal)
                )
            )
            if [
                (step.ordinal, step.tool, step.instruction, step.depends_on)
                for step in steps
            ] != [
                (i, tool, WORKFLOW_PROFILE, [i - 1] if i else [])
                for i, tool in enumerate(WORKFLOW_STEPS)
            ] or any(step.state != TaskState.SUCCEEDED for step in steps[:ordinal]):
                raise WorkflowUnavailable("The preceding workflow checks must pass.")
            step = steps[ordinal]
            expected = (
                TaskState.QUEUED if state == TaskState.RUNNING else TaskState.RUNNING
            )
            if step.state != expected:
                raise WorkflowUnavailable("The workflow step is no longer eligible.")
            step.state = state
            if state in {TaskState.SUCCEEDED, TaskState.FAILED}:
                step.handoff_summary = json.dumps(evidence, ensure_ascii=True)
            session.add(
                TaskEvent(
                    task_id=task.id,
                    step_id=step.id,
                    type="workflow.step",
                    payload_json={
                        "task_id": str(task.id),
                        "state": task.state,
                        "operation": step.tool,
                        "step_state": state,
                        "evidence": dict(evidence),
                    },
                    ts=self._approvals.now(),
                )
            )

    async def run(self, request: WorkerRequest, emit: EventSink) -> WorkerResult:
        results: list[dict[str, object]] = []
        deadline = monotonic() + request.timeout_seconds
        try:
            approval_id, scope = await asyncio.to_thread(self._load, request)
            assert scope.project_id is not None and request.lease_id is not None
            assert scope.workflow is not None
            for ordinal, operation in enumerate(WORKFLOW_STEPS):
                available = deadline - monotonic()
                if available <= 0:
                    return _result(ResultStatus.TIMED_OUT, results, "timeout")
                await asyncio.to_thread(
                    self._record_step, request, ordinal, TaskState.RUNNING, {}
                )
                evidence: dict[str, object]
                if ordinal == 0:
                    files = await asyncio.to_thread(
                        self._tools.run,
                        operation,
                        task_id=request.task_id,
                        lease_id=request.lease_id,
                        project_id=scope.project_id,
                        expected_directory=Path(scope.workflow.root),
                    )
                    if isinstance(files, ProjectFiles):
                        verified, evidence = True, {"entries": len(files.entries)}
                    else:
                        verified, evidence = False, {}
                elif ordinal == 1:
                    verified = await verify_browser(self._data_dir, available)
                    evidence = {"check": "pairing_form_visible"} if verified else {}
                else:
                    result = await self._explorer.dispatch_approved(
                        request, approval_id, scope
                    )
                    verified = result.status == ResultStatus.SUCCEEDED
                    evidence = (
                        {"effect": "downloads_available"}
                        if verified
                        else {
                            "error": result.error_code,
                        }
                    )
                evidence["verified"] = verified
                results.append({"operation": operation, **evidence})
                await asyncio.to_thread(
                    self._record_step,
                    request,
                    ordinal,
                    TaskState.SUCCEEDED if verified else TaskState.FAILED,
                    evidence,
                )
                if not verified:
                    return _result(
                        ResultStatus.FAILED, results, "workflow_check_failed"
                    )
                await emit(len(results) * 100 // len(WORKFLOW_STEPS))
        except (
            WorkflowUnavailable,
            ProjectUnavailableError,
            UnsafePathError,
            ToolDeniedError,
        ):
            return _result(ResultStatus.FAILED, results, "workflow_scope_unavailable")
        return _result(ResultStatus.SUCCEEDED, results)


def _result(
    status: ResultStatus,
    steps: list[dict[str, object]],
    error: str | None = None,
) -> WorkerResult:
    details: dict[str, object] = {"workflow_steps": steps}
    if status == ResultStatus.SUCCEEDED:
        details["skill"] = WORKFLOW_PROFILE
    return WorkerResult(
        status,
        "Workflow verified." if error is None else "Workflow stopped at a check.",
        False,
        error,
        details,
    )
