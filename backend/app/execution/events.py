"""Persist task events and read them using an exclusive SSE cursor."""

from collections.abc import Mapping
from datetime import datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.db.models import Task, TaskEvent, TaskStep
from app.execution.state_machine import (
    TERMINAL_STATES,
    TaskState,
    TransitionEvent,
    transition,
)


def apply_task_event(
    session: Session,
    task: Task,
    event: TransitionEvent,
    now: datetime,
    *,
    reason: str | None = None,
    result: Mapping[str, object] | None = None,
) -> None:
    previous = TaskState(task.state)
    state = transition(previous, event)
    task.state = state.value
    if state in TERMINAL_STATES:
        task.lease_id = None
        task.lease_pool = None
        task.lease_expires_at = None
        if state != TaskState.SUCCEEDED:
            session.execute(
                update(TaskStep)
                .where(
                    TaskStep.task_id == task.id, TaskStep.state.not_in(TERMINAL_STATES)
                )
                .values(state=state)
            )
    append_task_event(
        session,
        task,
        now,
        previous_state=previous,
        event=event,
        reason=reason,
        result=result,
    )


def append_task_event(
    session: Session,
    task: Task,
    now: datetime,
    *,
    previous_state: TaskState | None = None,
    event: TransitionEvent | None = None,
    reason: str | None = None,
    result: Mapping[str, object] | None = None,
) -> None:
    payload: dict[str, object] = {"task_id": str(task.id), "state": task.state}
    if previous_state is not None and event is not None:
        payload.update(previous_state=previous_state.value, transition=event.value)
    if reason is not None:
        payload["reason"] = reason
    if result is not None:
        payload["result"] = dict(result)
    session.add(
        TaskEvent(
            task_id=task.id,
            type="task.created" if event is None else "task.updated",
            payload_json=payload,
            ts=now,
        )
    )


def read_task_events(
    session: Session, task_id: UUID, *, after_id: int = 0, limit: int = 100
) -> list[TaskEvent]:
    if after_id < 0 or limit < 1:
        raise ValueError("An event cursor must be nonnegative and its limit positive.")
    return list(
        session.scalars(
            select(TaskEvent)
            .where(TaskEvent.task_id == task_id, TaskEvent.id > after_id)
            .order_by(TaskEvent.id)
            .limit(limit)
        )
    )
