"""Run persisted local tool steps through the registry's leased policy gate."""

import asyncio
import json
from dataclasses import asdict
from datetime import UTC, datetime
from math import isfinite
from time import monotonic
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.db.engine import sqlite_write_session
from app.db.models import Task, TaskEvent, TaskStep
from app.execution.state_machine import TaskState
from app.schemas.plan import PlanTool
from app.tools.downloads_controls import DownloadsControls
from app.tools.project_files import ProjectFiles
from app.tools.registry import ToolDeniedError, ToolNotRegisteredError, ToolRegistry
from app.tools.system_status import SystemStatus
from app.workers.base import (
    EventSink,
    ResultStatus,
    WorkerHealth,
    WorkerRequest,
    WorkerResult,
)

LOCAL_TOOL_WORKER = "local_tools"


def _verify(tool: str | None, output: object) -> tuple[bool, dict[str, object]]:
    if tool == PlanTool.SYSTEM_STATUS and isinstance(output, SystemStatus):
        valid = (
            isfinite(output.cpu_percent) and 0 <= output.cpu_percent <= 100
            and output.ram_total_bytes > 0
            and 0 <= output.ram_available_bytes <= output.ram_total_bytes
        )
        return valid, {"check": "system_metrics"}
    if tool == PlanTool.LIST_PROJECT_FILES and isinstance(output, ProjectFiles):
        return len(output.entries) <= 100, {"entries": len(output.entries)}
    if tool == PlanTool.DOWNLOADS_CONTROLS and isinstance(output, DownloadsControls):
        return output.status == "ok", {"controls": len(output.controls), "check": output.status}
    return False, {"error": "invalid_tool_result"}


class LocalToolWorker:
    name = LOCAL_TOOL_WORKER
    is_mock = False

    def __init__(self, engine: Engine, tools: ToolRegistry) -> None:
        self._engine = engine
        self._tools = tools

    async def health(self) -> WorkerHealth:
        return WorkerHealth.AVAILABLE

    async def cancel(self, task_id: UUID) -> None:
        """The dispatcher cancels run(), which waits for the active read to finish."""

    def _load_plan(self, task_id: UUID) -> tuple[UUID | None, list[TaskStep]]:
        with Session(self._engine) as session:
            task = session.get(Task, task_id)
            if task is None or task.requested_worker != LOCAL_TOOL_WORKER:
                raise ToolDeniedError("The task has no local tool plan.")
            steps = list(
                session.scalars(
                    select(TaskStep)
                    .where(TaskStep.task_id == task_id)
                    .order_by(TaskStep.ordinal)
                )
            )
            return task.project_id, steps

    def _record_step(
        self, task_id: UUID, lease_id: UUID, step: TaskStep, state: TaskState,
        evidence: dict[str, object] | None = None,
    ) -> None:
        with sqlite_write_session(self._engine) as session:
            task = session.get(Task, task_id)
            row = session.get(TaskStep, step.id)
            now = datetime.now(UTC)
            prior = TaskState.QUEUED if state == TaskState.RUNNING else TaskState.RUNNING
            if (
                task is None or row is None or row.task_id != task_id or row.state != prior
                or row.ordinal != step.ordinal or row.depends_on != step.depends_on
                or row.tool != step.tool or row.worker != step.worker
                or task.requested_worker != LOCAL_TOOL_WORKER or task.state != TaskState.RUNNING
                or task.lease_pool != "local" or task.lease_id != lease_id
                or task.lease_expires_at is None or task.lease_expires_at <= now
            ):
                raise ToolDeniedError("The local step is no longer eligible.")
            confirmed = set(session.scalars(
                select(TaskStep.ordinal).where(
                    TaskStep.task_id == task_id, TaskStep.state == TaskState.SUCCEEDED,
                    TaskStep.ordinal.in_(row.depends_on),
                )
            ))
            if confirmed != set(row.depends_on):
                raise ToolDeniedError("A local step prerequisite has not passed.")
            row.state = state
            if evidence is not None:
                row.handoff_summary = json.dumps(evidence, ensure_ascii=True)
            session.add(TaskEvent(
                task_id=task_id, step_id=row.id, type="workflow.step", ts=now,
                payload_json={
                    "task_id": str(task_id), "state": task.state, "operation": row.tool,
                    "step_state": state, "evidence": evidence or {},
                },
            ))

    def _run_step(
        self,
        request: WorkerRequest,
        lease_id: UUID,
        project_id: UUID | None,
        step: TaskStep,
        *,
        require_verified: bool,
    ) -> dict[str, object] | None:
        self._record_step(request.task_id, lease_id, step, TaskState.RUNNING)
        try:
            payload = self._tools.run(
                step.tool or "",
                task_id=request.task_id,
                lease_id=lease_id,
                project_id=project_id if step.tool == PlanTool.LIST_PROJECT_FILES else None,
            )
        except Exception:
            self._record_step(
                request.task_id, lease_id, step, TaskState.FAILED,
                {"verified": False, "error": "tool_failed"},
            )
            raise
        verified, evidence = _verify(step.tool, payload)
        evidence["verified"] = verified
        # Single Downloads reads have historically returned a friendly unavailable status.
        legacy_status = not require_verified and isinstance(payload, DownloadsControls)
        succeeded = verified or legacy_status
        self._record_step(
            request.task_id, lease_id, step,
            TaskState.SUCCEEDED if succeeded else TaskState.FAILED, evidence,
        )
        if not succeeded:
            return None
        return {"tool": step.tool, "output": asdict(payload)}

    async def run(self, request: WorkerRequest, emit: EventSink) -> WorkerResult:
        deadline = monotonic() + request.timeout_seconds
        lease_id = request.lease_id
        if lease_id is None:
            raise ToolDeniedError("The tool plan requires a local task lease.")
        project_id, steps = await asyncio.to_thread(self._load_plan, request.task_id)
        if not steps:
            return WorkerResult(
                ResultStatus.FAILED, "No local tools were planned.", False, "empty_plan"
            )
        if (
            len(steps) > 3 or len({step.tool for step in steps}) != len(steps)
            or any(
                step.ordinal != index or step.state != TaskState.QUEUED
                or step.worker != "local" or step.tool not in self._tools.tools
                or not isinstance(step.depends_on, list)
                or any(type(dep) is not int or not 0 <= dep < index for dep in step.depends_on)
                or len(set(step.depends_on)) != len(step.depends_on)
                or (step.tool == PlanTool.LIST_PROJECT_FILES and project_id is None)
                for index, step in enumerate(steps)
            )
        ):
            return WorkerResult(
                ResultStatus.FAILED, "The stored local workflow is invalid.",
                False, "invalid_dependency",
            )
        outputs: list[dict[str, object]] = []
        for step in steps:
            if monotonic() >= deadline:
                return WorkerResult(
                    ResultStatus.TIMED_OUT, "The local workflow deadline expired.",
                    False, "timeout",
                )
            operation = asyncio.create_task(
                asyncio.to_thread(
                    self._run_step, request, lease_id, project_id, step,
                    require_verified=len(steps) > 1,
                )
            )
            try:
                output = await asyncio.shield(operation)
            except asyncio.CancelledError:
                await asyncio.gather(operation, return_exceptions=True)
                raise
            except (ToolDeniedError, ToolNotRegisteredError):
                return WorkerResult(
                    ResultStatus.FAILED,
                    "The local tool was denied by policy.",
                    False,
                    "tool_denied",
                )
            if output is None:
                return WorkerResult(
                    ResultStatus.FAILED, "A local workflow step could not be verified.",
                    False, "workflow_check_failed",
                )
            outputs.append(output)
            await emit(len(outputs) * 100 // len(steps))
        return WorkerResult(
            ResultStatus.SUCCEEDED,
            "Local tools completed.",
            False,
            details={"steps": outputs},
        )
