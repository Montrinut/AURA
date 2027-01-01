"""SQLite task queue with transactional events and fenced worker leases."""

from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.db.engine import sqlite_write_session
from app.db.models import Project, Task, TaskEvent, TaskStep
from app.execution.events import append_task_event, apply_task_event, read_task_events
from app.execution.state_machine import (
    TERMINAL_STATES,
    InvalidTransitionError,
    TaskState,
    TransitionEvent,
)
from app.security.approvals import (
    APPROVAL_MOCK_WORKER,
    consume_mock_approval,
    prepare_mock_approval,
)


class WorkerPool(StrEnum):
    CLOUD = "cloud"
    LOCAL = "local"


class LeaseLostError(RuntimeError):
    """The lease is absent, stale, or owned by another claimant."""


class ProjectUnavailableError(LookupError):
    """The project does not exist or is inactive."""


class ApprovalModeConflictError(ValueError):
    """An idempotency key cannot switch the approval mode of an existing task."""


def _utc_now() -> datetime:
    return datetime.now(UTC)


class TaskQueue:
    def __init__(
        self,
        engine: Engine,
        *,
        lease_duration: timedelta = timedelta(seconds=30),
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        if lease_duration <= timedelta(0):
            raise ValueError("A task lease duration must be positive.")
        self._engine = engine
        self._lease_duration = lease_duration
        self._clock = clock

    def enqueue(
        self,
        *,
        goal: str,
        idempotency_key: str,
        requested_worker: str = "auto",
        priority: int = 0,
        conversation_id: UUID | None = None,
        project_id: UUID | None = None,
        deadline: datetime | None = None,
        prepare_mock: bool = False,
        require_approval: bool = False,
    ) -> Task:
        if not idempotency_key.strip() or len(idempotency_key) > 128:
            raise ValueError(
                "An idempotency key must be nonblank and at most 128 characters."
            )
        if require_approval and not prepare_mock:
            raise ValueError("Approval is supported for prepared mock tasks only.")
        if prepare_mock:
            requested_worker = APPROVAL_MOCK_WORKER if require_approval else "mock"
        with sqlite_write_session(self._engine) as session:
            existing = session.scalar(
                select(Task).where(Task.idempotency_key == idempotency_key)
            )
            if existing is not None:
                if prepare_mock and require_approval != (
                    existing.requested_worker == APPROVAL_MOCK_WORKER
                ):
                    raise ApprovalModeConflictError(
                        "The existing task uses a different approval mode."
                    )
                return existing

            if prepare_mock and project_id is not None:
                project = session.get(Project, project_id)
                if project is None or not project.active:
                    raise ProjectUnavailableError("The project is unavailable.")

            now = self._clock()
            task = Task(
                goal=goal,
                idempotency_key=idempotency_key,
                requested_worker=requested_worker,
                priority=priority,
                conversation_id=conversation_id,
                project_id=project_id,
                deadline=deadline,
                state=TaskState.QUEUED.value,
                created_at=now,
            )
            session.add(task)
            session.flush()
            append_task_event(session, task, now)
            if prepare_mock:
                apply_task_event(session, task, TransitionEvent.START_PLANNING, now)
                if require_approval:
                    prepare_mock_approval(session, task, now)
                else:
                    apply_task_event(session, task, TransitionEvent.PLAN_READY, now)
            return task

    @property
    def lease_duration(self) -> timedelta:
        return self._lease_duration

    def get(self, task_id: UUID) -> Task:
        with Session(self._engine) as session:
            return self._get(session, task_id)

    def list_tasks(self, *, limit: int, offset: int) -> list[Task]:
        with Session(self._engine) as session:
            return list(
                session.scalars(
                    select(Task)
                    .order_by(Task.created_at.desc(), Task.id.desc())
                    .limit(limit)
                    .offset(offset)
                )
            )

    def detail(self, task_id: UUID) -> tuple[Task, dict[str, object] | None]:
        with Session(self._engine) as session:
            task = self._get(session, task_id)
            if task.state not in TERMINAL_STATES:
                return task, None
            payload = session.scalar(
                select(TaskEvent.payload_json)
                .where(TaskEvent.task_id == task_id, TaskEvent.type == "task.updated")
                .order_by(TaskEvent.id.desc())
                .limit(1)
            )
            result = payload.get("result") if payload is not None else None
            return task, result if isinstance(result, dict) else None

    def event_batch(
        self, task_id: UUID, *, after_id: int, limit: int
    ) -> tuple[list[TaskEvent], bool]:
        with Session(self._engine) as session:
            # Read the state first so a terminal observation cannot miss its event.
            task = self._get(session, task_id)
            events = read_task_events(session, task_id, after_id=after_id, limit=limit)
            return events, task.state in TERMINAL_STATES

    def workflow_steps(self, task_id: UUID) -> list[tuple[TaskStep, bool]]:
        started = select(TaskEvent.id).where(
            TaskEvent.task_id == task_id, TaskEvent.step_id == TaskStep.id,
            TaskEvent.type == "workflow.step",
        ).exists()
        with Session(self._engine) as session:
            return [
                (step, bool(seen) or step.state in {TaskState.RUNNING, TaskState.SUCCEEDED})
                for step, seen in session.execute(
                    select(TaskStep, started).where(TaskStep.task_id == task_id)
                    .order_by(TaskStep.ordinal).limit(3)
                )
            ]

    def ready_tasks(
        self, *, limit: int = 100, requested_workers: tuple[str, ...] | None = None
    ) -> list[Task]:
        if limit < 1:
            raise ValueError("The ready task limit must be positive.")
        query = select(Task).where(Task.state == TaskState.READY.value)
        if requested_workers is not None:
            query = query.where(Task.requested_worker.in_(requested_workers))
        with Session(self._engine) as session:
            return list(
                session.scalars(
                    query.order_by(
                        Task.priority.desc(), Task.created_at, Task.id
                    ).limit(limit)
                )
            )

    def claim(self, task_id: UUID, pool: WorkerPool) -> Task | None:
        """Atomically start a ready task if its selected worker pool is free."""
        if not isinstance(pool, WorkerPool):
            raise ValueError("Select a known worker pool.")
        with sqlite_write_session(self._engine) as session:
            task = session.get(Task, task_id)
            if task is None or task.state != TaskState.READY.value:
                return None
            if (
                session.scalar(select(Task.id).where(Task.lease_pool == pool.value))
                is not None
            ):
                return None

            now = self._clock()
            if task.requested_worker == APPROVAL_MOCK_WORKER and (
                pool != WorkerPool.LOCAL
                or not consume_mock_approval(session, task, now)
            ):
                return None
            task.lease_id = uuid4()
            task.lease_pool = pool.value
            task.lease_expires_at = now + self._lease_duration
            apply_task_event(session, task, TransitionEvent.START_RUNNING, now)
            return task

    def advance(
        self, task_id: UUID, event: TransitionEvent, *, lease_id: UUID | None = None
    ) -> Task:
        """Apply a state event. A host cancellation request may target leased work."""
        if event in (TransitionEvent.START_RUNNING, TransitionEvent.INTERRUPT):
            raise ValueError(
                "Use the queue's claim or recovery operation for this event."
            )
        with sqlite_write_session(self._engine) as session:
            task = self._get(session, task_id)
            now = self._clock()
            if event is not TransitionEvent.REQUEST_CANCEL or lease_id is not None:
                self._check_lease(task, lease_id, now)
            apply_task_event(session, task, event, now)
            return task

    def renew(self, task_id: UUID, lease_id: UUID) -> datetime:
        if not isinstance(lease_id, UUID):
            raise LeaseLostError("The worker lease is no longer valid.")
        with sqlite_write_session(self._engine) as session:
            task = self._get(session, task_id)
            now = self._clock()
            self._check_lease(task, lease_id, now)
            expires_at = now + self._lease_duration
            task.lease_expires_at = expires_at
            return expires_at

    def request_cancel(self, task_id: UUID) -> Task:
        """Cancel idle work immediately or retain the lease until its worker stops."""
        with sqlite_write_session(self._engine) as session:
            task = self._get(session, task_id)
            if task.state in (TaskState.CANCEL_REQUESTED, TaskState.CANCELLED):
                return task
            now = self._clock()
            apply_task_event(session, task, TransitionEvent.REQUEST_CANCEL, now)
            if task.lease_id is None:
                apply_task_event(session, task, TransitionEvent.CONFIRM_CANCEL, now)
            return task

    def record_progress(
        self, task_id: UUID, lease_id: UUID, percent: int, *, mock: bool
    ) -> None:
        if not 0 <= percent <= 100:
            raise ValueError("Progress must be between 0 and 100.")
        with sqlite_write_session(self._engine) as session:
            task = self._get(session, task_id)
            now = self._clock()
            self._check_lease(task, lease_id, now)
            if task.state != TaskState.RUNNING:
                raise InvalidTransitionError("Progress requires a running task.")
            session.add(
                TaskEvent(
                    task_id=task.id,
                    type="task.progress",
                    payload_json={
                        "task_id": str(task.id),
                        "percent": percent,
                        "mock": mock,
                    },
                    ts=now,
                )
            )

    def finish(
        self,
        task_id: UUID,
        lease_id: UUID,
        event: TransitionEvent,
        *,
        result: Mapping[str, object],
        cancelled_result: Mapping[str, object],
        on_success: Callable[[Session, Task, Mapping[str, object], datetime], None] | None = None,
    ) -> None:
        """Commit the worker result, letting an already recorded cancel take precedence."""
        if event not in (
            TransitionEvent.SUCCEED,
            TransitionEvent.FAIL,
            TransitionEvent.TIME_OUT,
            TransitionEvent.CONFIRM_CANCEL,
        ):
            raise ValueError("Expected a terminal worker event.")
        with sqlite_write_session(self._engine) as session:
            task = self._get(session, task_id)
            now = self._clock()
            self._check_lease(task, lease_id, now)
            if task.state == TaskState.CANCEL_REQUESTED:
                event, result = TransitionEvent.CONFIRM_CANCEL, cancelled_result
            elif event is TransitionEvent.CONFIRM_CANCEL:
                apply_task_event(session, task, TransitionEvent.REQUEST_CANCEL, now)
            elif event is TransitionEvent.SUCCEED and task.state == TaskState.RUNNING:
                apply_task_event(session, task, TransitionEvent.START_VERIFYING, now)
            apply_task_event(session, task, event, now, result=result)
            if event == TransitionEvent.SUCCEED and on_success is not None:
                on_success(session, task, result, now)

    def interrupt(self, task_id: UUID, lease_id: UUID) -> None:
        """Record a dispatcher shutdown after the lease holder has stopped."""
        with sqlite_write_session(self._engine) as session:
            task = self._get(session, task_id)
            now = self._clock()
            self._check_lease(task, lease_id, now)
            apply_task_event(
                session,
                task,
                TransitionEvent.INTERRUPT,
                now,
                reason="dispatcher_shutdown",
            )

    def expire_leases(self) -> tuple[UUID, ...]:
        """Interrupt expired work. The dispatcher stops those jobs before dispatching more."""
        with sqlite_write_session(self._engine) as session:
            now = self._clock()
            tasks = session.scalars(
                select(Task)
                .where(Task.lease_expires_at <= now)
                .order_by(Task.lease_expires_at, Task.id)
            ).all()
            for task in tasks:
                apply_task_event(
                    session,
                    task,
                    TransitionEvent.INTERRUPT,
                    now,
                    reason="lease_expired",
                )
            return tuple(task.id for task in tasks)

    def recover_interrupted(self) -> tuple[UUID, ...]:
        """Interrupt persisted non-terminal work once at backend startup."""
        with sqlite_write_session(self._engine) as session:
            now = self._clock()
            tasks = session.scalars(
                select(Task)
                .where(Task.state.not_in(TERMINAL_STATES))
                .order_by(Task.created_at, Task.id)
            ).all()
            for task in tasks:
                apply_task_event(
                    session,
                    task,
                    TransitionEvent.INTERRUPT,
                    now,
                    reason="startup_recovery",
                )
            return tuple(task.id for task in tasks)

    @staticmethod
    def _get(session: Session, task_id: UUID) -> Task:
        task = session.get(Task, task_id)
        if task is None:
            raise LookupError("The task does not exist.")
        return task

    @staticmethod
    def _check_lease(task: Task, lease_id: UUID | None, now: datetime) -> None:
        if task.lease_id != lease_id or (
            lease_id is not None
            and (task.lease_expires_at is None or task.lease_expires_at <= now)
        ):
            raise LeaseLostError("The worker lease is no longer valid.")
