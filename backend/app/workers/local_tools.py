"""Run persisted local tool steps through the registry's leased policy gate."""

import asyncio
from dataclasses import asdict
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.db.engine import sqlite_write_session
from app.db.models import Task, TaskStep
from app.execution.state_machine import TaskState
from app.schemas.plan import PlanTool
from app.tools.registry import ToolDeniedError, ToolNotRegisteredError, ToolRegistry
from app.workers.base import (
    EventSink,
    ResultStatus,
    WorkerHealth,
    WorkerRequest,
    WorkerResult,
)

LOCAL_TOOL_WORKER = "local_tools"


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
        self, task_id: UUID, lease_id: UUID, step: TaskStep, state: TaskState
    ) -> None:
        with sqlite_write_session(self._engine) as session:
            task = session.get(Task, task_id)
            row = session.get(TaskStep, step.id)
            if (
                task is not None
                and row is not None
                and task.state == TaskState.RUNNING
                and task.lease_id == lease_id
                and task.lease_expires_at is not None
                and task.lease_expires_at > datetime.now(UTC)
            ):
                row.state = state

    def _run_step(
        self,
        request: WorkerRequest,
        lease_id: UUID,
        project_id: UUID | None,
        step: TaskStep,
    ) -> dict[str, object]:
        self._record_step(request.task_id, lease_id, step, TaskState.RUNNING)
        try:
            payload = self._tools.run(
                step.tool or "",
                task_id=request.task_id,
                lease_id=lease_id,
                project_id=project_id if step.tool == PlanTool.LIST_PROJECT_FILES else None,
            )
        except Exception:
            self._record_step(request.task_id, lease_id, step, TaskState.FAILED)
            raise
        self._record_step(request.task_id, lease_id, step, TaskState.SUCCEEDED)
        return {"tool": step.tool, "output": asdict(payload)}

    async def run(self, request: WorkerRequest, emit: EventSink) -> WorkerResult:
        lease_id = request.lease_id
        if lease_id is None:
            raise ToolDeniedError("The tool plan requires a local task lease.")
        project_id, steps = await asyncio.to_thread(self._load_plan, request.task_id)
        if not steps:
            return WorkerResult(
                ResultStatus.FAILED, "No local tools were planned.", False, "empty_plan"
            )
        completed: set[int] = set()
        outputs: list[dict[str, object]] = []
        for step in steps:
            if not completed.issuperset(step.depends_on):
                return WorkerResult(
                    ResultStatus.FAILED,
                    "A tool dependency was not satisfied.",
                    False,
                    "invalid_dependency",
                )
            operation = asyncio.create_task(
                asyncio.to_thread(self._run_step, request, lease_id, project_id, step)
            )
            try:
                outputs.append(await asyncio.shield(operation))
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
            completed.add(step.ordinal)
            await emit(len(completed) * 100 // len(steps))
        return WorkerResult(
            ResultStatus.SUCCEEDED,
            "Local tools completed.",
            False,
            details={"steps": outputs},
        )
