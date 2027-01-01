"""Store approval decisions and authorize exact, leased actions transactionally."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from hashlib import sha256
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.db.engine import sqlite_write_session
from app.db.models import Approval, AuditLog, Task, TaskStep
from app.execution.events import apply_task_event
from app.execution.state_machine import TERMINAL_STATES, TaskState, TransitionEvent
from app.projects import (
    ProjectUnavailableError,
    resolve_project_directory,
    resolve_project_path,
)
from app.security.paths import UnsafePathError
from app.security.policy import (
    BROWSER_FIXTURE_ACTION,
    CHECKPOINT_ACTIONS,
    CHECKPOINT_WORKER,
    CLOUD_ACTION,
    CLOUD_EDIT_ACTION,
    CLOUD_WORKERS,
    EXPLORER_ACTIONS,
    EXPLORER_WORKER,
    MCP_FIXTURE_ACTION,
    MOCK_ACTION,
    TERMINAL_ACTION,
    TERMINAL_WORKER,
    WORKFLOW_PROFILE,
    WORKFLOW_STEPS,
    WORKFLOW_WORKER,
    WRITE_ACTIONS,
    ActionScope,
    PolicyDecision,
    evaluate,
)

APPROVAL_MOCK_WORKER = "mock_approved"


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    DENIED = "denied"
    EXPIRED = "expired"
    CONSUMED = "consumed"


class DecisionOutcome(StrEnum):
    APPROVED = "approved"
    DENIED = "denied"
    NOT_FOUND = "not_found"
    UNAVAILABLE = "unavailable"
    SCOPE_CHANGED = "scope_changed"


@dataclass(frozen=True)
class ExecutionChecks:
    """Host-verified safeguards, supplied by a trusted future runner."""

    isolated_workspace: bool = False
    checkpoint_created: bool = False
    verified_desktop_ticket: bool = False


def _scope_hash(payload: dict[str, object], expires_at: datetime) -> str:
    document = {"scope": payload, "expires_at": expires_at.astimezone(UTC).isoformat()}
    content = json.dumps(
        document, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    )
    return sha256(content.encode("ascii")).hexdigest()


def _audit(
    session: Session,
    *,
    action: str,
    actor: str,
    outcome: str,
    now: datetime,
    task_id: UUID | None,
) -> None:
    session.add(
        AuditLog(action=action, actor=actor, task_id=task_id, outcome=outcome, ts=now)
    )


def _expire(session: Session, approval: Approval, now: datetime) -> None:
    if (
        approval.status in {ApprovalStatus.PENDING, ApprovalStatus.APPROVED}
        and approval.expires_at <= now
    ):
        approval.status = ApprovalStatus.EXPIRED
        _audit(
            session,
            action="approval.expire",
            actor="policy",
            outcome="expired",
            now=now,
            task_id=approval.task_id,
        )


def _create_pending(session: Session, scope: ActionScope, now: datetime) -> Approval:
    expiry = now + timedelta(minutes=10)
    payload = scope.payload()
    approval = Approval(
        task_id=scope.task_id,
        scope_hash=_scope_hash(payload, expiry),
        scope_json=payload,
        status=ApprovalStatus.PENDING,
        expires_at=expiry,
    )
    session.add(approval)
    session.flush()
    return approval


def _mock_scope(task: Task) -> ActionScope:
    return ActionScope(
        task.id,
        *MOCK_ACTION,
        "mock",
        project_id=task.project_id,
        data=(sha256(task.goal.encode("utf-8")).hexdigest(),),
    )


def _is_mock_approval(approval: Approval) -> bool:
    return (
        approval.scope_json.get("tool"),
        approval.scope_json.get("action"),
    ) == MOCK_ACTION


def prepare_mock_approval(session: Session, task: Task, now: datetime) -> None:
    scope = _mock_scope(task)
    if evaluate(scope) != PolicyDecision.REQUIRE_APPROVAL:
        raise ValueError("The mock scope does not meet the approval policy.")
    _prepare_task_approval(session, task, scope, now)


def prepare_terminal_approval(
    session: Session, task: Task, scope: ActionScope, now: datetime
) -> None:
    if (
        task.id != scope.task_id
        or task.requested_worker != TERMINAL_WORKER
        or (scope.tool, scope.action) != TERMINAL_ACTION
        or evaluate(scope) != PolicyDecision.REQUIRE_APPROVAL
        or task.project_id != scope.project_id
    ):
        raise ValueError("The Terminal scope does not meet the approval policy.")
    _prepare_task_approval(session, task, scope, now)


def prepare_chat_review_approval(
    session: Session, task: Task, scope: ActionScope, now: datetime
) -> None:
    if (
        scope.chat_review is None
        or (scope.tool, scope.action) not in {CLOUD_ACTION, CLOUD_EDIT_ACTION}
        or task.id != scope.task_id
        or task.requested_worker != scope.worker
        or task.project_id != scope.project_id
        or task.goal != scope.chat_review.prompt
        or evaluate(scope) != PolicyDecision.REQUIRE_APPROVAL
    ):
        raise ValueError("The chat review scope does not meet the approval policy.")
    _prepare_task_approval(session, task, scope, now)


def prepare_checkpoint_approval(
    session: Session, task: Task, scope: ActionScope, now: datetime
) -> None:
    if (
        task.id != scope.task_id or task.requested_worker != CHECKPOINT_WORKER
        or task.project_id != scope.project_id or scope.checkpoint is None
        or evaluate(scope) != PolicyDecision.REQUIRE_APPROVAL
    ):
        raise ValueError("The checkpoint scope does not meet the approval policy.")
    _prepare_task_approval(session, task, scope, now)


def prepare_explorer_approval(
    session: Session, task: Task, scope: ActionScope, now: datetime
) -> None:
    if (
        scope.explorer is None or task.id != scope.task_id or task.project_id != scope.project_id
        or task.requested_worker != scope.worker
        or evaluate(scope) != PolicyDecision.REQUIRE_APPROVAL
    ):
        raise ValueError("The Explorer proposal does not meet the approval policy.")
    _prepare_task_approval(session, task, scope, now)


def _prepare_task_approval(
    session: Session, task: Task, scope: ActionScope, now: datetime
) -> None:
    _create_pending(session, scope, now)
    _audit(
        session,
        action="approval.request",
        actor="policy",
        outcome=PolicyDecision.REQUIRE_APPROVAL,
        now=now,
        task_id=task.id,
    )
    apply_task_event(session, task, TransitionEvent.REQUIRE_APPROVAL, now)


def consume_mock_approval(session: Session, task: Task, now: datetime) -> bool:
    """Consume only the current mock scope in the same transaction as the claim."""
    approved = session.scalars(
        select(Approval).where(
            Approval.task_id == task.id, Approval.status == ApprovalStatus.APPROVED
        )
    )
    scope = _mock_scope(task)
    allowed = False
    for approval in approved:
        if not _is_mock_approval(approval):
            continue
        _expire(session, approval, now)
        if (
            approval.status == ApprovalStatus.APPROVED
            and evaluate(scope) == PolicyDecision.REQUIRE_APPROVAL
            and approval.scope_hash == _scope_hash(scope.payload(), approval.expires_at)
            and approval.scope_hash
            == _scope_hash(approval.scope_json, approval.expires_at)
        ):
            approval.status = ApprovalStatus.CONSUMED
            allowed = True
            break
    _audit(
        session,
        action="policy.authorize",
        actor="policy",
        outcome="allow" if allowed else "deny",
        now=now,
        task_id=task.id,
    )
    if not allowed:
        apply_task_event(
            session, task, TransitionEvent.INTERRUPT, now, reason="approval_unavailable"
        )
    return allowed


def _task_active(task: Task | None) -> bool:
    return (
        task is not None
        and task.state not in TERMINAL_STATES
        and task.state != TaskState.CANCEL_REQUESTED
    )


def _check_paths(session: Session, task: Task, scope: ActionScope) -> bool:
    if scope.project_id is None:
        return True
    if task.project_id != scope.project_id:
        return False
    try:
        project_scope = scope.terminal or scope.chat_review or scope.workflow
        if project_scope is not None and project_scope.root != str(
            resolve_project_directory(session, project_id=scope.project_id, relative_path=".")
        ):
            return False
        for relative in scope.files:
            if scope.tool == "list_project_files":
                resolve_project_directory(
                    session, project_id=scope.project_id, relative_path=relative
                )
            elif not resolve_project_path(
                session, project_id=scope.project_id, relative_path=relative
            ).is_file():
                return False
    except (ProjectUnavailableError, UnsafePathError, OSError):
        return False
    return True


def _workflow_ready(session: Session, task: Task) -> bool:
    steps = list(session.scalars(
        select(TaskStep).where(TaskStep.task_id == task.id).order_by(TaskStep.ordinal)
    ))
    return (
        [(step.ordinal, step.tool, step.instruction, step.depends_on) for step in steps]
        == [(i, tool, WORKFLOW_PROFILE, [i - 1] if i else [])
            for i, tool in enumerate(WORKFLOW_STEPS)]
        and [step.state for step in steps]
        == [TaskState.SUCCEEDED, TaskState.SUCCEEDED, TaskState.RUNNING]
        and all(step.handoff_summary for step in steps[:2])
    )


class ApprovalService:
    def __init__(
        self,
        engine: Engine,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._engine = engine
        self._clock = clock

    def now(self) -> datetime:
        """Return the shared time for an approval-gated operation."""
        return self._clock()

    def request(self, scope: ActionScope) -> Approval | None:
        """Record a proposal from the backend. Rejected scope is never stored."""
        with sqlite_write_session(self._engine) as session:
            task = session.get(Task, scope.task_id)
            ruling = evaluate(scope)
            if (
                not _task_active(task)
                or task is None
                or (scope.tool, scope.action) in {MOCK_ACTION, TERMINAL_ACTION}
                or scope.chat_review is not None
                or scope.explorer is not None
                or scope.checkpoint is not None
                or (
                    ruling != PolicyDecision.DENY
                    and not _check_paths(session, task, scope)
                )
            ):
                ruling = PolicyDecision.DENY
            now = self._clock()
            _audit(
                session,
                action="approval.request",
                actor="policy",
                outcome=ruling,
                now=now,
                task_id=task.id if task is not None else None,
            )
            if ruling != PolicyDecision.REQUIRE_APPROVAL:
                return None
            return _create_pending(session, scope, now)

    def list_pending(self) -> list[Approval]:
        with Session(self._engine) as session:
            return list(
                session.scalars(
                    select(Approval)
                    .join(Task)
                    .where(
                        Approval.status == ApprovalStatus.PENDING,
                        Approval.expires_at > self._clock(),
                        Task.state.not_in(
                            TERMINAL_STATES | {TaskState.CANCEL_REQUESTED}
                        ),
                    )
                    .order_by(Approval.expires_at, Approval.id)
                )
            )

    def decide(
        self, approval_id: UUID, displayed_hash: str, *, approve: bool
    ) -> DecisionOutcome:
        with sqlite_write_session(self._engine) as session:
            now = self._clock()
            approval = session.get(Approval, approval_id)
            if approval is None:
                outcome = DecisionOutcome.NOT_FOUND
            else:
                _expire(session, approval, now)
                task = session.get(Task, approval.task_id)
                demo = _is_mock_approval(approval)
                pair = (
                    approval.scope_json.get("tool"), approval.scope_json.get("action")
                )
                gated_worker = None
                if demo:
                    gated_worker = APPROVAL_MOCK_WORKER
                elif pair == TERMINAL_ACTION:
                    gated_worker = TERMINAL_WORKER
                elif pair in CHECKPOINT_ACTIONS and "checkpoint" in approval.scope_json:
                    gated_worker = CHECKPOINT_WORKER
                elif pair[0] == EXPLORER_WORKER and isinstance(pair[1], str) and pair[1] in EXPLORER_ACTIONS:
                    gated_worker = WORKFLOW_WORKER if "workflow" in approval.scope_json else EXPLORER_WORKER
                worker = approval.scope_json.get("worker")
                if (
                    pair in {CLOUD_ACTION, CLOUD_EDIT_ACTION} and "chat_review" in approval.scope_json
                    and isinstance(worker, str) and worker in CLOUD_WORKERS
                ):
                    gated_worker = worker
                if (
                    gated_worker is not None
                    and task is not None
                    and task.requested_worker == gated_worker
                    and task.state == TaskState.WAITING_APPROVAL
                    and approval.status == ApprovalStatus.EXPIRED
                ):
                    apply_task_event(
                        session, task, TransitionEvent.EXPIRE_APPROVAL, now
                    )
                if approval.status != ApprovalStatus.PENDING or not _task_active(task):
                    outcome = DecisionOutcome.UNAVAILABLE
                elif gated_worker is not None and (
                    task is None
                    or task.requested_worker != gated_worker
                    or task.state != TaskState.WAITING_APPROVAL
                ):
                    outcome = DecisionOutcome.UNAVAILABLE
                elif (
                    displayed_hash != approval.scope_hash
                    or displayed_hash
                    != _scope_hash(approval.scope_json, approval.expires_at)
                    or (
                        demo
                        and task is not None
                        and displayed_hash
                        != _scope_hash(_mock_scope(task).payload(), approval.expires_at)
                    )
                ):
                    outcome = DecisionOutcome.SCOPE_CHANGED
                else:
                    outcome = (
                        DecisionOutcome.APPROVED if approve else DecisionOutcome.DENIED
                    )
                    approval.status = outcome.value
                    approval.decided_at = now
                    if gated_worker is not None and task is not None:
                        apply_task_event(
                            session,
                            task,
                            TransitionEvent.APPROVE
                            if approve
                            else TransitionEvent.DENY,
                            now,
                        )
            _audit(
                session,
                action="approval.approve" if approve else "approval.deny",
                actor="owner",
                outcome=outcome,
                now=now,
                task_id=approval.task_id if approval is not None else None,
            )
            return outcome

    def authorize(
        self,
        scope: ActionScope,
        *,
        lease_id: UUID,
        approval_id: UUID | None = None,
        checks: ExecutionChecks = ExecutionChecks(),
    ) -> bool:
        """Recheck actual scope and consume a matching approval before protected I/O."""
        with sqlite_write_session(self._engine) as session:
            task = session.get(Task, scope.task_id)
            approval = (
                session.get(Approval, approval_id) if approval_id is not None else None
            )
            ruling = evaluate(scope)
            pair = (scope.tool, scope.action)
            pool = "cloud" if pair in {CLOUD_ACTION, CLOUD_EDIT_ACTION} else "local"
            safe_paths = (
                ruling != PolicyDecision.DENY
                and pair != MOCK_ACTION
                and task is not None
                and (pair != TERMINAL_ACTION or task.requested_worker == TERMINAL_WORKER)
                and (scope.checkpoint is None or task.requested_worker == CHECKPOINT_WORKER)
                and (scope.explorer is None or task.requested_worker == scope.worker)
                and (scope.workflow is None or _workflow_ready(session, task))
                and (
                    scope.chat_review is None
                    or (
                        task.requested_worker == scope.worker
                        and task.goal == scope.chat_review.prompt
                    )
                )
                and _check_paths(session, task, scope)
            )
            now = self._clock()
            if approval is not None and approval.task_id == scope.task_id:
                _expire(session, approval, now)
            valid_lease = (
                task is not None
                and task.state == TaskState.RUNNING
                and task.lease_id == lease_id
                and task.lease_pool == pool
                and task.lease_expires_at is not None
                and task.lease_expires_at > now
            )
            allowed = False
            if valid_lease and safe_paths:
                if ruling == PolicyDecision.ALLOW:
                    allowed = approval_id is None
                elif (
                    approval is not None
                    and approval.task_id == scope.task_id
                    and approval.status == ApprovalStatus.APPROVED
                    and (
                        checks.verified_desktop_ticket if scope.explorer is not None
                        else pair in {MCP_FIXTURE_ACTION, BROWSER_FIXTURE_ACTION}
                        or checks.isolated_workspace
                    )
                    and (pair not in WRITE_ACTIONS or checks.checkpoint_created)
                    and approval.scope_hash
                    == _scope_hash(scope.payload(), approval.expires_at)
                    and approval.scope_hash
                    == _scope_hash(approval.scope_json, approval.expires_at)
                ):
                    approval.status = ApprovalStatus.CONSUMED
                    allowed = True
            _audit(
                session,
                action="policy.authorize",
                actor="policy",
                outcome="allow" if allowed else "deny",
                now=now,
                task_id=task.id if task is not None else None,
            )
            return allowed
