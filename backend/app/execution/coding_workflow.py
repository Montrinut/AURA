"""Sequence independent cloud approvals and a local checkpoint verification."""

import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from hashlib import sha256
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import or_, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.db.engine import sqlite_write_session
from app.db.models import Approval, CodingWorkflow, Task
from app.execution.checkpoints import CheckpointError, queue_workflow_verification
from app.execution.events import append_task_event, apply_task_event
from app.execution.state_machine import TERMINAL_STATES, TaskState, TransitionEvent
from app.execution.workspace import WorkspaceExportError
from app.projects import ProjectUnavailableError
from app.security.approvals import prepare_chat_review_approval
from app.security.paths import UnsafePathError
from app.security.policy import (
    CHECKPOINT_WORKER,
    CLOUD_WORKERS,
    ActionScope,
    PolicyDecision,
    evaluate,
)
from app.workers.chat_review import review_scope

type Provider = Literal["claude", "codex"]


class CodingWorkflowError(ValueError):
    """The requested workflow cannot safely be queued."""


@dataclass(frozen=True, slots=True)
class ProviderInput:
    provider: Provider
    instruction: str
    files: tuple[str, ...]


def _scope(
    session: Session,
    project_id: UUID,
    role: ProviderInput,
    *,
    task_id: UUID,
    edit: bool,
) -> ActionScope:
    scope = review_scope(
        session,
        task_id,
        project_id,
        role.provider,
        role.instruction,
        role.files,
        propose_edit=edit,
    )
    if evaluate(scope) != PolicyDecision.REQUIRE_APPROVAL:
        raise CodingWorkflowError("The file scope is not allowed.")
    return scope


def _queue_provider(session: Session, scope: ActionScope, now: datetime) -> UUID:
    assert scope.chat_review is not None
    task = Task(
        id=scope.task_id,
        project_id=scope.project_id,
        goal=scope.chat_review.prompt,
        requested_worker=scope.worker,
        state=TaskState.QUEUED,
        created_at=now,
    )
    session.add(task)
    session.flush()
    append_task_event(session, task, now)
    apply_task_event(session, task, TransitionEvent.START_PLANNING, now)
    prepare_chat_review_approval(session, task, scope, now)
    return task.id


def _task_state(session: Session, task: Task) -> str:
    if task.state == TaskState.WAITING_APPROVAL:
        expiry = session.scalar(
            select(Approval.expires_at).where(Approval.task_id == task.id)
        )
        if expiry is not None and expiry <= datetime.now(UTC):
            return TaskState.EXPIRED
    return task.state


class CodingWorkflows:
    def __init__(self, engine: Engine, providers: frozenset[str]) -> None:
        self._engine = engine
        self._providers = providers

    def create(
        self,
        request_key: str,
        project_id: UUID,
        reviewer: ProviderInput,
        implementer: ProviderInput,
    ) -> UUID:
        if reviewer.provider == implementer.provider:
            raise CodingWorkflowError(
                "Choose distinct providers for review and implementation."
            )
        inputs = json.dumps(
            [str(project_id), asdict(reviewer), asdict(implementer)], sort_keys=True
        )
        fingerprint = sha256(inputs.encode()).hexdigest()
        with sqlite_write_session(self._engine) as session:
            previous = session.scalar(
                select(CodingWorkflow).where(CodingWorkflow.request_key == request_key)
            )
            if previous is not None:
                if previous.request_fingerprint != fingerprint:
                    raise CodingWorkflowError(
                        "The request key was used with a different scope."
                    )
                return previous.id
            if not {reviewer.provider, implementer.provider} <= self._providers:
                raise CodingWorkflowError("Both CLI providers must be configured.")
            review = _scope(session, project_id, reviewer, task_id=uuid4(), edit=False)
            implementation = _scope(
                session, project_id, implementer, task_id=uuid4(), edit=True
            )
            row = CodingWorkflow(
                request_key=request_key,
                request_fingerprint=fingerprint,
                reviewer_id=_queue_provider(session, review, datetime.now(UTC)),
                implementation_scope=implementation.payload(),
            )
            session.add(row)
            session.flush()
            return row.id

    def view(self, workflow_id: UUID) -> dict[str, object]:
        with Session(self._engine) as session:
            row = session.get(CodingWorkflow, workflow_id)
            if row is None:
                raise LookupError("The coding workflow is unavailable.")
            reviewer = session.get_one(Task, row.reviewer_id)
            stages = [
                ("reviewer", reviewer.requested_worker, reviewer.id),
                ("implementer", row.implementation_scope["worker"], row.implementer_id),
                ("verifier", CHECKPOINT_WORKER, row.verifier_id),
            ]
            state = "pending"
            current = "reviewer"
            steps = []
            for role, worker, task_id in stages:
                step_state = "not_started"
                if task_id is not None:
                    step_state = _task_state(session, session.get_one(Task, task_id))
                    current = role
                    state = (
                        "stopped"
                        if step_state in TERMINAL_STATES - {TaskState.SUCCEEDED}
                        else "active"
                    )
                    if step_state == TaskState.SUCCEEDED and role == "verifier":
                        state = "succeeded"
                steps.append(
                    {
                        "role": role,
                        "worker": worker,
                        "task_id": task_id,
                        "state": step_state,
                    }
                )
            if row.stop_reason is not None:
                state = "no_changes" if row.stop_reason == "no_changes" else "stopped"
            return {
                "id": row.id,
                "project_id": reviewer.project_id,
                "state": state,
                "current_role": current,
                "stop_reason": row.stop_reason,
                "steps": steps,
            }

    def on_success(
        self,
        session: Session,
        task: Task,
        result: Mapping[str, object],
        now: datetime,
    ) -> None:
        if task.requested_worker not in CLOUD_WORKERS:
            return
        row = session.scalar(
            select(CodingWorkflow).where(
                or_(
                    CodingWorkflow.reviewer_id == task.id,
                    CodingWorkflow.implementer_id == task.id,
                )
            )
        )
        if row is None or row.stop_reason is not None:
            return
        if task.id == row.reviewer_id and row.implementer_id is None:
            self._start_implementation(session, row, task, now)
        elif task.id == row.implementer_id and row.verifier_id is None:
            details = result.get("details")
            if (
                isinstance(details, dict)
                and details.get("mode") == "propose_edit"
                and details.get("changes") == []
            ):
                row.stop_reason = "no_changes"
                return
            try:
                row.verifier_id = queue_workflow_verification(session, task.id, now)
            except (LookupError, CheckpointError, UnsafePathError):
                row.stop_reason = "checkpoint_unavailable"

    def _start_implementation(
        self,
        session: Session,
        row: CodingWorkflow,
        reviewer: Task,
        now: datetime,
    ) -> None:
        frozen = row.implementation_scope
        if frozen["worker"] not in self._providers or reviewer.project_id is None:
            row.stop_reason = "provider_unavailable"
            return
        role = ProviderInput(
            frozen["worker"], frozen["chat_review"]["prompt"], tuple(frozen["files"])
        )
        try:
            scope = _scope(
                session,
                reviewer.project_id,
                role,
                task_id=UUID(frozen["task_id"]),
                edit=True,
            )
        except (
            OSError,
            UnsafePathError,
            ProjectUnavailableError,
            WorkspaceExportError,
            CodingWorkflowError,
        ):
            row.stop_reason = "implementation_scope_changed"
            return
        if frozen != scope.payload():
            row.stop_reason = "implementation_scope_changed"
            return
        row.implementer_id = _queue_provider(session, scope, now)
