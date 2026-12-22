"""Persist local chat turns and queue policy-approved read-only plans."""

import asyncio
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from graphlib import TopologicalSorter
from hashlib import sha256
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.agents.planner import Planner
from app.db.engine import sqlite_write_session
from app.db.models import AuditLog, Conversation, Message, Project, Task, TaskStep
from app.execution.events import append_task_event, apply_task_event
from app.execution.state_machine import TaskState, TransitionEvent
from app.schemas.plan import (
    Plan,
    PlanCatalog,
    PlanIntent,
    PlanStep,
    WorkerHint,
)
from app.security.policy import PolicyDecision, evaluate
from app.tools.registry import ToolNotRegisteredError, ToolRegistry
from app.workers.local_tools import LOCAL_TOOL_WORKER
from app.workers.ollama import ChatMessage

_RECENT_MESSAGES = 6
_RECENT_CHARS = 350
_SUMMARY_CHARS = 800

type ChatWorker = Literal["auto", "local", "codex", "claude"]
type TurnStatus = Literal[
    "reply", "clarification", "accepted", "denied", "worker_unavailable"
]


class ConversationNotFoundError(LookupError):
    """The conversation is not available."""


class ChatProjectUnavailableError(LookupError):
    """The selected project is missing or disabled."""


class ChatRequestConflictError(ValueError):
    """An idempotency key was reused with different input."""


@dataclass(frozen=True)
class TurnRequest:
    message: str
    idempotency_key: str
    worker: ChatWorker
    project_id: UUID | None

    def fingerprint(self) -> str:
        return sha256(
            json.dumps([self.message, self.worker, str(self.project_id)]).encode(
                "utf-8"
            )
        ).hexdigest()


class TurnResult(BaseModel):
    message_id: UUID
    status: TurnStatus
    reply: str
    requested_worker: ChatWorker
    selected_worker: Literal["local"] | None = None
    task_id: UUID | None = None


@dataclass(frozen=True)
class _Context:
    summary: str
    recent: list[ChatMessage]
    projects: frozenset[str]


@dataclass(frozen=True)
class _Outcome:
    status: TurnStatus
    reply: str
    task_id: UUID | None = None
    project_id: UUID | None = None
    steps: tuple[PlanStep, ...] = ()


def _conversation(session: Session, conversation_id: UUID) -> Conversation:
    row = session.get(Conversation, conversation_id)
    if row is None:
        raise ConversationNotFoundError("The conversation does not exist.")
    return row


def _recent(session: Session, conversation_id: UUID) -> list[Message]:
    newest = session.scalars(
        select(Message)
        .where(
            Message.conversation_id == conversation_id,
            Message.role.in_(("user", "assistant")),
        )
        .order_by(Message.created_at.desc(), Message.id.desc())
        .limit(_RECENT_MESSAGES)
    ).all()
    return list(reversed(newest))


def _previous(
    session: Session, conversation_id: UUID, request: TurnRequest
) -> TurnResult | None:
    message = session.scalar(
        select(Message).where(
            Message.conversation_id == conversation_id,
            Message.idempotency_key == request.idempotency_key,
        )
    )
    if message is None:
        return None
    if message.request_fingerprint != request.fingerprint():
        raise ChatRequestConflictError(
            "That idempotency key already belongs to a different message."
        )
    return TurnResult.model_validate(message.response_json)


def _localized(message: str, thai: str, english: str) -> str:
    return thai if any("\u0e00" <= char <= "\u0e7f" for char in message) else english


class ChatOrchestrator:
    def __init__(self, engine: Engine, planner: Planner, tools: ToolRegistry) -> None:
        self._engine = engine
        self._planner = planner
        self._tools = tools
        # Bound the number of locks while keeping distinct conversations independent in most cases.
        self._locks = tuple(asyncio.Lock() for _ in range(16))

    def create_conversation(self, title: str) -> Conversation:
        with sqlite_write_session(self._engine) as session:
            conversation = Conversation(title=title)
            session.add(conversation)
            session.flush()
            return conversation

    def conversations(self, limit: int, offset: int) -> list[Conversation]:
        with Session(self._engine) as session:
            return list(
                session.scalars(
                    select(Conversation)
                    .order_by(Conversation.updated_at.desc(), Conversation.id.desc())
                    .limit(limit)
                    .offset(offset)
                )
            )

    def history(self, conversation_id: UUID, limit: int, offset: int) -> list[Message]:
        with Session(self._engine) as session:
            _conversation(session, conversation_id)
            newest = session.scalars(
                select(Message)
                .where(
                    Message.conversation_id == conversation_id,
                    Message.role.in_(("user", "assistant")),
                )
                .order_by(Message.created_at.desc(), Message.id.desc())
                .limit(limit)
                .offset(offset)
            ).all()
            return list(reversed(newest))

    async def send(self, conversation_id: UUID, request: TurnRequest) -> TurnResult:
        async with self._locks[conversation_id.int % len(self._locks)]:
            context = await asyncio.to_thread(self._context, conversation_id, request)
            if isinstance(context, TurnResult):
                return context
            plan = await self._planner.plan(
                request.message,
                catalog=PlanCatalog(
                    tools=self._tools.tools, project_ids=context.projects
                ),
                history=context.recent,
                summary=context.summary,
            )
            outcome = self._route(plan, request)
            commit = asyncio.create_task(
                asyncio.to_thread(self._persist, conversation_id, request, outcome)
            )
            try:
                return await asyncio.shield(commit)
            except asyncio.CancelledError:
                await asyncio.gather(commit, return_exceptions=True)
                raise

    def _context(
        self, conversation_id: UUID, request: TurnRequest
    ) -> TurnResult | _Context:
        with Session(self._engine) as session:
            conversation = _conversation(session, conversation_id)
            previous = _previous(session, conversation_id, request)
            if previous is not None:
                return previous
            projects = select(Project.id).where(Project.active.is_(True))
            if request.project_id is not None:
                projects = projects.where(Project.id == request.project_id)
            project_ids = frozenset(
                str(project_id) for project_id in session.scalars(projects)
            )
            if request.project_id is not None and not project_ids:
                raise ChatProjectUnavailableError(
                    "The selected project is unavailable."
                )
            recent: list[ChatMessage] = []
            for row in _recent(session, conversation_id):
                role: Literal["user", "assistant"] = (
                    "user" if row.role == "user" else "assistant"
                )
                recent.append({"role": role, "content": row.content[:_RECENT_CHARS]})
            return _Context(conversation.summary, recent, project_ids)

    def _route(self, plan: Plan, request: TurnRequest) -> _Outcome:
        if plan.intent == PlanIntent.CHAT and not plan.requires_clarification:
            assert plan.reply is not None
            return _Outcome("reply", plan.reply)
        if request.worker in {"codex", "claude"}:
            return _Outcome(
                "worker_unavailable",
                _localized(
                    request.message,
                    "Worker ที่เลือกยังไม่พร้อมสำหรับงานนี้ครับ",
                    "The requested worker is unavailable for this task.",
                ),
            )
        if plan.requires_clarification:
            assert plan.question is not None
            return _Outcome("clarification", plan.question)
        project_ids = {
            UUID(step.project_id) for step in plan.steps if step.project_id is not None
        }
        if len(project_ids) > 1:
            return _Outcome(
                "clarification",
                _localized(
                    request.message,
                    "ต้องการให้ตรวจโครงการไหนก่อนครับ?",
                    "Which project should I check first?",
                ),
            )
        task_id = uuid4()
        try:
            scopes = [
                self._tools.scope_for(
                    step.tool,
                    task_id=task_id,
                    project_id=UUID(step.project_id) if step.project_id else None,
                )
                for step in plan.steps
            ]
        except ToolNotRegisteredError:
            scopes = []
        if (
            not scopes
            or any(
                step.worker_hint not in {WorkerHint.AUTO, WorkerHint.LOCAL}
                for step in plan.steps
            )
            or any(evaluate(scope) != PolicyDecision.ALLOW for scope in scopes)
        ):
            return _Outcome(
                "denied",
                _localized(
                    request.message,
                    "นโยบายไม่อนุญาตให้ดำเนินงานตามแผนนี้ครับ",
                    "Policy does not allow this plan to run.",
                ),
            )
        return _Outcome(
            "accepted",
            _localized(
                request.message,
                "ส่งงานเข้าคิวในเครื่องแล้วครับ",
                "The task was queued on this machine.",
            ),
            task_id,
            next(iter(project_ids), None),
            plan.steps,
        )

    def _persist(
        self, conversation_id: UUID, request: TurnRequest, outcome: _Outcome
    ) -> TurnResult:
        with sqlite_write_session(self._engine) as session:
            conversation = _conversation(session, conversation_id)
            previous = _previous(session, conversation_id, request)
            if previous is not None:
                return previous
            for project_id in {request.project_id, outcome.project_id} - {None}:
                if (
                    session.scalar(
                        select(Project.id).where(
                            Project.id == project_id, Project.active.is_(True)
                        )
                    )
                    is None
                ):
                    raise ChatProjectUnavailableError(
                        "The selected project is unavailable."
                    )

            now = max(
                datetime.now(UTC), conversation.updated_at + timedelta(microseconds=1)
            )
            recent = _recent(session, conversation_id)
            overflow = max(0, len(recent) + 2 - _RECENT_MESSAGES)
            if overflow:
                excerpts = [
                    f"{row.role}: {row.content[:_RECENT_CHARS]}"
                    for row in recent[:overflow]
                ]
                conversation.summary = "\n".join(
                    filter(None, (conversation.summary, *excerpts))
                )[-_SUMMARY_CHARS:]
            conversation.updated_at = now + timedelta(microseconds=1)

            user = Message(
                id=uuid4(),
                conversation_id=conversation_id,
                role="user",
                content=request.message,
                idempotency_key=request.idempotency_key,
                request_fingerprint=request.fingerprint(),
                created_at=now,
            )
            result = TurnResult(
                message_id=user.id,
                status=outcome.status,
                reply=outcome.reply,
                requested_worker=request.worker,
                task_id=outcome.task_id,
                selected_worker=None
                if outcome.status in {"denied", "worker_unavailable"}
                else "local",
            )
            user.response_json = result.model_dump(mode="json")
            session.add_all(
                [
                    user,
                    Message(
                        conversation_id=conversation_id,
                        role="assistant",
                        content=outcome.reply,
                        created_at=conversation.updated_at,
                    ),
                ]
            )
            if outcome.task_id is not None:
                self._queue_plan(session, conversation_id, request, outcome, now)
            if outcome.status in {"accepted", "denied"}:
                session.add(
                    AuditLog(
                        action="chat.plan",
                        actor="policy",
                        outcome=outcome.status,
                        task_id=outcome.task_id,
                        ts=now,
                    )
                )
            return result

    @staticmethod
    def _queue_plan(
        session: Session,
        conversation_id: UUID,
        request: TurnRequest,
        outcome: _Outcome,
        now: datetime,
    ) -> None:
        task = Task(
            id=outcome.task_id,
            conversation_id=conversation_id,
            project_id=outcome.project_id,
            goal=request.message,
            requested_worker=LOCAL_TOOL_WORKER,
            state=TaskState.QUEUED,
            created_at=now,
        )
        session.add(task)
        session.flush()
        append_task_event(session, task, now)
        apply_task_event(session, task, TransitionEvent.START_PLANNING, now)
        graph = {step.id: step.depends_on for step in outcome.steps}
        ordinals = {
            step_id: index
            for index, step_id in enumerate(TopologicalSorter(graph).static_order())
        }
        session.add_all(
            TaskStep(
                task_id=task.id,
                ordinal=ordinals[step.id],
                worker="local",
                tool=step.tool,
                instruction=step.tool,
                depends_on=[ordinals[dep] for dep in step.depends_on],
                state=TaskState.QUEUED,
            )
            for step in outcome.steps
        )
        apply_task_event(session, task, TransitionEvent.PLAN_READY, now)
