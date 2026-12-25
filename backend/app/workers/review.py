"""Execute a persisted read-only review DAG with registered fixture workers."""

import asyncio
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from re import fullmatch
from time import monotonic
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.db.engine import sqlite_write_session
from app.db.models import Project, Task, TaskStep
from app.execution.queue import LeaseLostError, WorkerPool
from app.execution.state_machine import TaskState
from app.schemas.plan import PlanTool, WorkerHint
from app.workers.base import (
    EventSink,
    ResultStatus,
    Worker,
    WorkerHealth,
    WorkerRequest,
    WorkerResult,
)

REVIEW_WORKER = "review_workflow"
REVIEW_PROVIDERS = frozenset({WorkerHint.CLAUDE, WorkerHint.CODEX})
MAX_INSTRUCTION_BYTES = 1024
MAX_HANDOFF_BYTES = 4096
MAX_SUMMARY_BYTES = 768
MAX_FACTS = 3

_STEP_STATE = {
    ResultStatus.SUCCEEDED: TaskState.SUCCEEDED,
    ResultStatus.FAILED: TaskState.FAILED,
    ResultStatus.CANCELLED: TaskState.CANCELLED,
    ResultStatus.TIMED_OUT: TaskState.TIMED_OUT,
}


class InvalidReviewPlan(ValueError):
    """Stored review steps or context could not be used."""


@dataclass
class _Run:
    worker: Worker | None = None
    cancelled: bool = False


@dataclass(frozen=True)
class _Scope:
    project_id: UUID
    facts: dict[str, str]


def valid_project_fact(name: str, value: str) -> bool:
    return (
        bool(fullmatch(r"[a-zA-Z0-9_.-]{1,64}", name))
        and 1 <= len(value.encode("utf-8")) <= 256
    )


def _definition(step: TaskStep) -> tuple[int, str, str | None, str, list[int]]:
    return step.ordinal, step.worker, step.tool, step.instruction, step.depends_on


async def _database[T](operation: Callable[[], T]) -> T:
    pending = asyncio.create_task(asyncio.to_thread(operation))
    try:
        return await asyncio.shield(pending)
    except asyncio.CancelledError:
        await asyncio.gather(pending, return_exceptions=True)
        raise


async def _ignore_step_progress(_percent: int) -> None:
    pass


class ReviewWorkflowWorker:
    name = REVIEW_WORKER
    is_mock = True

    def __init__(self, engine: Engine, workers: Mapping[str, Worker]) -> None:
        if set(workers) != REVIEW_PROVIDERS or any(
            not worker.is_mock or worker.name != name
            for name, worker in workers.items()
        ):
            raise ValueError(
                "Review workflows require named Claude and Codex fixtures."
            )
        self._engine = engine
        self._workers = dict(workers)
        self._runs: dict[UUID, _Run] = {}

    async def health(self) -> WorkerHealth:
        return WorkerHealth.AVAILABLE

    async def cancel(self, task_id: UUID) -> None:
        active = self._runs.get(task_id)
        if active is not None:
            active.cancelled = True
            if active.worker is not None:
                await active.worker.cancel(task_id)

    @staticmethod
    def _leased_task(session: Session, request: WorkerRequest) -> Task:
        task = session.get(Task, request.task_id)
        if (
            task is None
            or task.requested_worker != REVIEW_WORKER
            or task.lease_id is None
            or task.lease_id != request.lease_id
            or task.lease_pool != WorkerPool.LOCAL
            or task.lease_expires_at is None
            or task.lease_expires_at <= datetime.now(UTC)
            or task.state != TaskState.RUNNING
        ):
            raise LeaseLostError("A running review task lease is required.")
        return task

    @staticmethod
    def _check_scope(session: Session, task: Task, scope: _Scope) -> None:
        project = session.get(Project, scope.project_id)
        if (
            project is None
            or not project.active
            or task.project_id != scope.project_id
            or task.review_facts != scope.facts
        ):
            raise InvalidReviewPlan("The review project or fact snapshot changed.")

    def _steps(self, request: WorkerRequest) -> tuple[_Scope, list[TaskStep]]:
        with Session(self._engine) as session:
            task = self._leased_task(session, request)
            facts = task.review_facts
            if (
                task.project_id is None
                or not isinstance(facts, dict)
                or len(facts) > MAX_FACTS
                or any(
                    not isinstance(value, str) or not valid_project_fact(name, value)
                    for name, value in facts.items()
                )
            ):
                raise InvalidReviewPlan("The stored review scope is invalid.")
            scope = _Scope(task.project_id, facts.copy())
            self._check_scope(session, task, scope)
            steps = list(
                session.scalars(
                    select(TaskStep)
                    .where(TaskStep.task_id == request.task_id)
                    .order_by(TaskStep.ordinal)
                )
            )
            if not 1 <= len(steps) <= 3 or any(
                step.ordinal != ordinal
                or step.worker not in self._workers
                or step.tool != PlanTool.WORKER_REVIEW
                or step.state != TaskState.QUEUED
                or len(set(step.depends_on)) != len(step.depends_on)
                or any(
                    type(dep) is not int or not 0 <= dep < ordinal
                    for dep in step.depends_on
                )
                for ordinal, step in enumerate(steps)
            ):
                raise InvalidReviewPlan("The review graph is invalid.")
            return scope, steps

    def _start(self, request: WorkerRequest, scope: _Scope, step: TaskStep) -> str:
        with sqlite_write_session(self._engine) as session:
            task = self._leased_task(session, request)
            self._check_scope(session, task, scope)
            row = session.get_one(TaskStep, step.id)
            if (
                row.task_id != task.id
                or row.state != TaskState.QUEUED
                or _definition(row) != _definition(step)
            ):
                raise InvalidReviewPlan("The review step or project is unavailable.")
            dependencies = list(
                session.scalars(
                    select(TaskStep)
                    .where(
                        TaskStep.task_id == task.id,
                        TaskStep.ordinal.in_(row.depends_on),
                    )
                    .order_by(TaskStep.ordinal)
                )
            )
            if len(dependencies) != len(row.depends_on) or any(
                item.state != TaskState.SUCCEEDED or item.handoff_summary is None
                for item in dependencies
            ):
                raise InvalidReviewPlan("A review dependency did not complete.")
            packet = json.dumps(
                {
                    "instruction": row.instruction,
                    "project_facts": scope.facts,
                    "dependency_summaries": [
                        {
                            "ordinal": item.ordinal,
                            "worker": item.worker,
                            "summary": item.handoff_summary,
                        }
                        for item in dependencies
                    ],
                },
                ensure_ascii=False,
            )
            if len(packet.encode("utf-8")) > MAX_HANDOFF_BYTES:
                raise InvalidReviewPlan(
                    "The review handoff exceeds the supported size."
                )
            row.state = TaskState.RUNNING
            row.attempts += 1
            return packet

    def _finish(
        self,
        request: WorkerRequest,
        scope: _Scope,
        step: TaskStep,
        result: WorkerResult,
    ) -> str | None:
        summary = None
        if result.status == ResultStatus.SUCCEEDED:
            summary = result.summary.encode("utf-8", errors="replace")[
                :MAX_SUMMARY_BYTES
            ].decode("utf-8", errors="ignore")
        with sqlite_write_session(self._engine) as session:
            task = self._leased_task(session, request)
            self._check_scope(session, task, scope)
            row = session.get_one(TaskStep, step.id)
            if (
                row.task_id != task.id
                or row.state != TaskState.RUNNING
                or _definition(row) != _definition(step)
            ):
                raise InvalidReviewPlan("The review step is not running.")
            row.state = _STEP_STATE[result.status]
            row.handoff_summary = summary
        return summary

    async def run(self, request: WorkerRequest, emit: EventSink) -> WorkerResult:
        active = _Run()
        if request.task_id in self._runs:
            raise InvalidReviewPlan("The review workflow is already running.")
        self._runs[request.task_id] = active
        started = monotonic()
        outputs: list[dict[str, object]] = []
        try:
            scope, steps = await _database(lambda: self._steps(request))
            deadline = started + request.timeout_seconds
            for step in steps:
                if active.cancelled:
                    return WorkerResult(
                        ResultStatus.CANCELLED, "Review workflow cancelled.", True
                    )
                if monotonic() >= deadline:
                    return WorkerResult(
                        ResultStatus.TIMED_OUT,
                        "Review workflow timed out.",
                        True,
                        "timeout",
                    )
                packet = await _database(lambda: self._start(request, scope, step))
                if active.cancelled:
                    return WorkerResult(
                        ResultStatus.CANCELLED, "Review workflow cancelled.", True
                    )
                available = deadline - monotonic()
                if available <= 0:
                    return WorkerResult(
                        ResultStatus.TIMED_OUT,
                        "Review workflow timed out.",
                        True,
                        "timeout",
                    )
                worker = self._workers[step.worker]
                active.worker = worker
                try:
                    result = await worker.run(
                        replace(request, prompt=packet, timeout_seconds=available),
                        _ignore_step_progress,
                    )
                finally:
                    active.worker = None
                if active.cancelled:
                    return WorkerResult(
                        ResultStatus.CANCELLED, "Review workflow cancelled.", True
                    )
                summary = await _database(
                    lambda: self._finish(request, scope, step, result)
                )
                if result.status != ResultStatus.SUCCEEDED:
                    return WorkerResult(
                        result.status,
                        "A review step did not complete.",
                        True,
                        "review_step_failed",
                    )
                outputs.append(
                    {"ordinal": step.ordinal, "worker": step.worker, "summary": summary}
                )
                await emit(len(outputs) * 100 // len(steps))
        except InvalidReviewPlan:
            return WorkerResult(
                ResultStatus.FAILED,
                "The review plan is invalid.",
                True,
                "invalid_review_plan",
            )
        finally:
            del self._runs[request.task_id]
        return WorkerResult(
            ResultStatus.SUCCEEDED,
            "Fixture review completed.",
            True,
            details={"steps": outputs},
        )
