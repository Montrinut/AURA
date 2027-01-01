"""Persist local chat turns and queue policy-approved read-only plans."""

import asyncio
import json
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from graphlib import TopologicalSorter
from hashlib import sha256
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.agents.chat_intent import explicitly_requests_cloud
from app.agents.planner import Planner
from app.db.engine import sqlite_write_session
from app.db.models import (
    AuditLog,
    Conversation,
    Message,
    Project,
    ProjectFact,
    Task,
    TaskStep,
)
from app.execution.events import append_task_event, apply_task_event
from app.execution.state_machine import TaskState, TransitionEvent
from app.execution.workspace import WorkspaceExportError
from app.projects import ProjectUnavailableError, resolve_project_directory
from app.routing.live import LiveRouting, ModelRouteDeferred, RouteEvidence
from app.schemas.plan import (
    Plan,
    PlanCatalog,
    PlanIntent,
    PlanStep,
    PlanTool,
    WorkerHint,
)
from app.security.approvals import (
    prepare_chat_review_approval,
    prepare_explorer_approval,
    prepare_terminal_approval,
)
from app.security.paths import UnsafePathError
from app.security.policy import (
    WORKFLOW_PROFILE,
    WORKFLOW_STEPS,
    ActionScope,
    PolicyDecision,
    evaluate,
)
from app.tools.registry import ToolNotRegisteredError, ToolRegistry
from app.workers.chat_review import review_scope
from app.workers.explorer import explorer_request, propose
from app.workers.local_tools import LOCAL_TOOL_WORKER
from app.workers.ollama import ChatMessage
from app.workers.review import (
    MAX_FACTS,
    MAX_INSTRUCTION_BYTES,
    REVIEW_PROVIDERS,
    REVIEW_WORKER,
    valid_project_fact,
)
from app.workers.terminal import TIMEOUT_SECONDS, syntax_request, syntax_scope
from app.workers.workflow import has_verified_skill, workflow_request, workflow_scope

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
    review_files: tuple[str, ...] = ()
    mode: Literal["review", "propose_edit"] = "review"
    local_only: bool = False

    def fingerprint(self) -> str:
        fields: list[object] = [self.message, self.worker, str(self.project_id)]
        if self.review_files:
            fields.append(self.review_files)
        if self.mode == "propose_edit":
            fields.append(self.mode)
        if self.local_only:
            fields.append("local_only")
        return sha256(
            json.dumps(fields).encode("utf-8")
        ).hexdigest()


class TurnResult(BaseModel):
    message_id: UUID
    status: TurnStatus
    reply: str
    requested_worker: ChatWorker
    selected_worker: Literal["local", "codex", "claude"] | None = None
    task_id: UUID | None = None
    route: RouteEvidence | None = None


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
    approval: ActionScope | None = None
    route: RouteEvidence | None = None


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
    def __init__(
        self,
        engine: Engine,
        planner: Planner,
        tools: ToolRegistry,
        *,
        data_dir: Path | None = None,
        cloud_workers: frozenset[str] = frozenset(),
        routing: LiveRouting | None = None,
    ) -> None:
        self._engine = engine
        self._planner = planner
        self._tools = tools
        self._data_dir = data_dir
        self._cloud_workers = cloud_workers
        self._routing = routing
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
            terminal = syntax_request(request.message)
            explorer = explorer_request(request.message)
            workflow = workflow_request(request.message)
            if request.worker in {"codex", "claude"} or request.review_files or request.mode == "propose_edit":
                outcome = await asyncio.to_thread(self._review_outcome, request)
            elif explicitly_requests_cloud(request.message):
                outcome = _Outcome("worker_unavailable", _localized(
                    request.message, "เลือกตัวประมวลผล CLI และไฟล์ที่ต้องการอนุมัติก่อนครับ",
                    "Choose the CLI provider and the files to approve first.",
                ), route=RouteEvidence(worker="cloud", status="denied", reasons=(
                    "An explicit provider and file scope are required.",
                )))
            elif explorer is not None and request.worker in {"auto", "local"}:
                outcome = await asyncio.to_thread(self._explorer_outcome, request, explorer)
            elif workflow is not None and request.worker in {"auto", "local"}:
                command = workflow.group("command").casefold()
                outcome = await asyncio.to_thread(
                    self._workflow_outcome, request, workflow.group("project"),
                    command.startswith("rerun") or command.endswith("ที่ยืนยันแล้ว"),
                )
            elif terminal is not None:
                outcome = await asyncio.to_thread(
                    self._terminal_outcome, request, terminal.group("project")
                )
            else:
                outcome = await self._plan_turn(request, context)
            if outcome.approval is not None and self._routing is not None:
                evidence = self._routing.approval(outcome.approval.worker)
                if evidence.status == "deferred":
                    outcome = _Outcome("worker_unavailable", _localized(
                        request.message, "ระบบรับงานยังไม่พร้อมครับ",
                        "The task dispatcher is unavailable.",
                    ), route=evidence)
                else:
                    outcome = replace(outcome, route=evidence)
            commit = asyncio.create_task(
                asyncio.to_thread(self._persist, conversation_id, request, outcome)
            )
            try:
                return await asyncio.shield(commit)
            except asyncio.CancelledError:
                await asyncio.gather(commit, return_exceptions=True)
                raise

    async def _plan_turn(self, request: TurnRequest, context: _Context) -> _Outcome:
        evidence = None
        routing = self._routing

        async def before_model() -> None:
            nonlocal evidence
            assert routing is not None
            evidence = await routing.model()
            if evidence.status != "selected":
                raise ModelRouteDeferred(evidence)

        try:
            plan = await self._planner.plan_chat_turn(
                request.message,
                catalog=PlanCatalog(tools=self._tools.tools, project_ids=context.projects),
                selected_project=request.project_id, history=context.recent, summary=context.summary,
                before_model=before_model if routing is not None else None,
            )
        except ModelRouteDeferred as error:
            return _Outcome("worker_unavailable", _localized(
                request.message, "พักงานที่ต้องใช้โมเดลในเครื่องไว้ก่อนครับ รายละเอียดอยู่ด้านล่าง",
                "Local inference is deferred. See the route details below.",
            ), route=error.evidence)
        outcome = self._route(plan, request)
        return replace(outcome, route=evidence) if outcome.route is None else outcome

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
        denied = (
            not scopes
            or any(
                step.worker_hint not in {WorkerHint.AUTO, WorkerHint.LOCAL}
                for step in plan.steps
            )
            or any(evaluate(scope) != PolicyDecision.ALLOW for scope in scopes)
        )
        evidence = self._routing.reads(PolicyDecision.DENY if denied else PolicyDecision.ALLOW) if self._routing else None
        if denied:
            return _Outcome(
                "denied",
                _localized(
                    request.message,
                    "นโยบายไม่อนุญาตให้ดำเนินงานตามแผนนี้ครับ",
                    "Policy does not allow this plan to run.",
                ),
                route=evidence,
            )
        if evidence is not None and evidence.status != "selected":
            return _Outcome("worker_unavailable", _localized(
                request.message, "เครื่องมือในเครื่องยังไม่พร้อมรับงานครับ",
                "The local tool dispatcher is unavailable.",
            ), route=evidence)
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
            route=evidence,
        )

    def _terminal_outcome(
        self, request: TurnRequest, project_name: str | None
    ) -> _Outcome:
        unavailable = _Outcome(
            "worker_unavailable",
            _localized(
                request.message,
                "ตรวจ syntax ไม่ได้ โปรดตรวจว่าโครงการมีไฟล์ Python ใน "
                "backend/app, backend/tests, src หรือ tests และอยู่ในขอบเขตที่รองรับครับ",
                "Syntax check unavailable. Check for supported Python sources in "
                "backend/app, backend/tests, src or tests.",
            ),
        )
        if self._data_dir is None or request.worker not in {"auto", "local"}:
            return unavailable
        with Session(self._engine) as session:
            query = select(Project).where(Project.active.is_(True))
            if request.project_id is not None:
                query = query.where(Project.id == request.project_id)
            project_name = project_name.strip().casefold() if project_name else None
            projects = [
                project
                for project in session.scalars(query)
                if project_name is None
                or project_name in {project.name.casefold(), str(project.id)}
            ]
            if len(projects) != 1:
                return _Outcome(
                    "clarification",
                    _localized(
                        request.message,
                        "ระบุชื่อหรือรหัสโครงการที่ลงทะเบียน เช่น ตรวจ syntax Python ของ AURA",
                        "Specify one registered project by name or ID, "
                        "for example: check Python syntax for AURA.",
                    ),
                )
            task_id, project_id = uuid4(), projects[0].id
            try:
                scope = syntax_scope(session, self._data_dir, task_id, project_id)
            except (OSError, UnsafePathError, ProjectUnavailableError, WorkspaceExportError):
                return unavailable
        terminal = scope.terminal
        if terminal is None or evaluate(scope) != PolicyDecision.REQUIRE_APPROVAL:
            return unavailable
        approval_notice = _localized(
            request.message,
            f"รออนุมัติในหน้างานก่อนตรวจ syntax ของไฟล์ Python {len(scope.files)} ไฟล์ "
            f"(สูงสุด {TIMEOUT_SECONDS:g} วินาที)",
            f"Approve in Tasks before checking {len(scope.files)} Python files "
            f"({TIMEOUT_SECONDS:g} seconds maximum).",
        )
        workspace_label = _localized(request.message, "โฟลเดอร์รันงาน", "Workspace")
        reply = (
            f"{approval_notice}\nargv {json.dumps(terminal.argv, ensure_ascii=False)}"
            f"\n{workspace_label} {terminal.cwd}"
        )
        return _Outcome("accepted", reply, task_id, project_id, approval=scope)

    def _review_outcome(self, request: TurnRequest) -> _Outcome:
        if request.local_only:
            return _Outcome("denied", _localized(
                request.message, "คำขอนี้อนุญาตให้ใช้เฉพาะเครื่องโฮสต์ครับ",
                "This request is restricted to the local host.",
            ), route=RouteEvidence(worker=request.worker, status="denied", reasons=("Task data is local-only.",)))
        if request.worker not in self._cloud_workers:
            return _Outcome("worker_unavailable", _localized(
                request.message, "CLI ที่เลือกยังไม่ได้เปิดใช้งานบนเครื่องโฮสต์ครับ",
                "The selected CLI worker is disabled on the host.",
            ), route=RouteEvidence(worker=request.worker, status="deferred", reasons=("Worker is disabled.",)))
        if request.project_id is None or not request.review_files:
            return _Outcome("clarification", _localized(
                request.message, "เลือกโครงการและระบุไฟล์ที่จะส่งให้ผู้ให้บริการครับ",
                "Choose a registered project and the files to send to the provider.",
            ))
        task_id = uuid4()
        try:
            with Session(self._engine) as session:
                scope = review_scope(
                    session, task_id, request.project_id, request.worker,
                    request.message, request.review_files,
                    propose_edit=request.mode == "propose_edit",
                )
                if evaluate(scope) != PolicyDecision.REQUIRE_APPROVAL:
                    raise WorkspaceExportError("The review scope is not allowed.")
        except (OSError, UnsafePathError, ProjectUnavailableError, WorkspaceExportError):
            return _Outcome("denied", _localized(
                request.message,
                "ไฟล์หรือข้อความอยู่นอกขอบเขตที่ส่งได้ ตรวจพาธและขนาดไฟล์แล้วลองใหม่ครับ",
                "Check the relative paths, file types, and input size before retrying.",
            ), route=RouteEvidence(worker=request.worker, status="denied", reasons=("Policy denies the requested action.",)))
        provider = "Codex" if request.worker == "codex" else "Claude Code"
        notice = _localized(
            request.message,
            f"ไปที่หน้างานเพื่ออนุมัติข้อความและไฟล์ที่จะส่งให้ {provider} สำหรับการอ่านและวิเคราะห์",
            f"Approve the instruction and these files in Tasks before sending them to {provider} for analysis.",
        )
        if request.mode == "propose_edit":
            notice = _localized(
                request.message,
                f"ไปที่หน้างานเพื่ออนุมัติข้อความและไฟล์ที่จะส่งให้ {provider} เสนอแก้ในสำเนา",
                f"Approve the instruction and these files in Tasks for {provider} to propose edits in a copy.",
            )
        return _Outcome(
            "accepted", f"{notice}\n" + "\n".join(scope.files),
            task_id, request.project_id, approval=scope,
        )

    def _explorer_outcome(self, request: TurnRequest, operation: str) -> _Outcome:
        task_id = uuid4()
        scope, status = propose(task_id, operation)
        if scope is None or scope.explorer is None:
            if status == "target_changed":
                return _Outcome("clarification", _localized(
                    request.message,
                    "หาเป้าหมายไม่ได้ครับ หากต้องการย่อ ให้เปิด Downloads ไว้เพียงหน้าต่างเดียว",
                    "The target could not be identified. To minimize, leave one Downloads window visible.",
                ))
            if status == "revoked":
                return _Outcome("worker_unavailable", _localized(
                    request.message, "เจ้าของเครื่องรับการควบคุมคืนแล้วครับ",
                    "The host has revoked desktop control.",
                ))
            return _Outcome("worker_unavailable", _localized(
                request.message,
                "ติดต่อ Desktop Helper สำหรับคำสั่ง Explorer ไม่ได้ เปิดตัวช่วยด้วย --enable-chat-explorer แล้วลองใหม่ครับ",
                "Start the Desktop Helper with --enable-chat-explorer and try again.",
            ))
        window = scope.explorer.window
        instruction = (
            _localized(request.message, "เปิดโฟลเดอร์ Downloads ใน File Explorer",
                       "Open the Downloads known folder in File Explorer")
            if window is None else
            _localized(request.message, f"ย่อหน้าต่าง Downloads หมายเลข {window}",
                       f"Minimize the Downloads window with ID {window}")
        )
        notice = _localized(
            request.message, "อนุมัติในหน้างานก่อนดำเนินการครับ",
            "Approve the action in Tasks before it runs.",
        )
        if window is not None:
            notice += " " + _localized(
                request.message, "ให้หน้าต่างนี้อยู่ด้านหน้าบนเครื่องโฮสต์ตอนอนุมัติ",
                "Keep that window in the foreground on the host when you approve.",
            )
        return _Outcome("accepted", f"{instruction}\n{notice}", task_id, approval=scope)

    def _workflow_outcome(
        self, request: TurnRequest, name: str | None, reuse: bool
    ) -> _Outcome:
        with Session(self._engine) as session:
            query = select(Project).where(Project.active.is_(True))
            if request.project_id is not None:
                query = query.where(Project.id == request.project_id)
            key = name.strip().casefold() if name else None
            projects = [
                row for row in session.scalars(query)
                if key is None or key in {row.name.casefold(), str(row.id)}
            ]
            if len(projects) != 1:
                return _Outcome("clarification", _localized(
                    request.message, "ระบุชื่อโครงการสำหรับเวิร์กโฟลว์ Downloads ครับ",
                    "Choose a registered project for the Downloads workflow.",
                ))
            project = projects[0]
            if reuse and not has_verified_skill(session, project.id):
                return _Outcome("clarification", _localized(
                    request.message, "โครงการนี้ยังไม่มีเวิร์กโฟลว์ Downloads ที่ตรวจผ่านครบทุกขั้นครับ",
                    "This project does not have a verified Downloads workflow yet.",
                ))
            try:
                root = resolve_project_directory(session, project_id=project.id, relative_path=".")
            except (OSError, ProjectUnavailableError, UnsafePathError):
                return _Outcome("denied", _localized(
                    request.message, "เปิดโครงการที่ลงทะเบียนไว้ไม่ได้ครับ",
                    "The registered project is unavailable.",
                ))
            task_id, project_id, project_name = uuid4(), project.id, project.name

        preview, _ = propose(task_id, "open_downloads")
        if preview is None:
            return _Outcome("worker_unavailable", _localized(
                request.message, "เปิด Desktop Helper ด้วย --enable-chat-explorer แล้วลองใหม่ครับ",
                "Start the Desktop Helper with --enable-chat-explorer and retry.",
            ))
        scope = workflow_scope(task_id, project_id, str(root))
        if evaluate(scope) != PolicyDecision.REQUIRE_APPROVAL:
            return _Outcome("denied", _localized(
                request.message, "ขอบเขตโครงการนี้ใช้กับเวิร์กโฟลว์ไม่ได้ครับ",
                "This project scope cannot be used for the workflow.",
            ))
        return _Outcome(
            "accepted",
            _localized(
                request.message,
                f"ตรวจรายการไฟล์ระดับแรกของ {project_name} แล้วตรวจหน้าจับคู่ AURA "
                "ในเบราว์เซอร์ออฟไลน์ หากทั้งสองขั้นผ่านจึงเปิด Downloads ครับ โปรดอนุมัติในหน้างาน",
                f"Check the project root of {project_name}, verify the AURA pairing page in an "
                "offline browser, then open Downloads only if both checks pass. Approve in Tasks.",
            ),
            task_id, project_id, approval=scope,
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
            selected_worker: Literal["local", "codex", "claude"] | None = "local"
            if outcome.status in {"denied", "worker_unavailable"}:
                selected_worker = None
            if (
                outcome.approval is not None
                and outcome.approval.chat_review is not None
                and (request.worker == "codex" or request.worker == "claude")
            ):
                selected_worker = request.worker
            result = TurnResult(
                message_id=user.id,
                status=outcome.status,
                reply=outcome.reply,
                requested_worker=request.worker,
                task_id=outcome.task_id,
                selected_worker=selected_worker,
                route=outcome.route or (RouteEvidence(
                    worker=outcome.approval.worker, status="approval_required", reasons=(
                        "An approved scope is required by policy.",
                    ),
                ) if outcome.approval is not None else None),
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
            requested_worker=outcome.approval.worker if outcome.approval else LOCAL_TOOL_WORKER,
            state=TaskState.QUEUED,
            created_at=now,
        )
        session.add(task)
        session.flush()
        append_task_event(session, task, now)
        apply_task_event(session, task, TransitionEvent.START_PLANNING, now)
        if outcome.approval is not None:
            if outcome.approval.workflow is not None:
                session.add_all(TaskStep(
                    task_id=task.id, ordinal=i, worker=outcome.approval.worker,
                    tool=tool, instruction=WORKFLOW_PROFILE,
                    depends_on=[i - 1] if i else [], state=TaskState.QUEUED,
                ) for i, tool in enumerate(WORKFLOW_STEPS))
            if outcome.approval.chat_review is not None:
                prepare_chat_review_approval(session, task, outcome.approval, now)
            elif outcome.approval.explorer is not None:
                prepare_explorer_approval(session, task, outcome.approval, now)
            else:
                prepare_terminal_approval(session, task, outcome.approval, now)
            return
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


def remember_project_fact(
    engine: Engine, project_id: UUID, name: str, value: str
) -> None:
    """Record an explicit fact from a trusted backend caller."""
    if not valid_project_fact(name, value):
        raise ValueError("A project fact requires a bounded name and value.")
    with sqlite_write_session(engine) as session:
        project = session.get(Project, project_id)
        if project is None or not project.active:
            raise ValueError("The review project is unavailable.")
        session.merge(ProjectFact(project_id=project_id, name=name, value=value))


def enqueue_review_workflow(
    engine: Engine,
    *,
    project_id: UUID,
    goal: str,
    plan: Plan,
    idempotency_key: str,
    fact_names: tuple[str, ...] = (),
) -> UUID:
    """Queue a trusted fixture review and snapshot its selected project facts."""
    plan = Plan.model_validate(plan.model_dump())
    if (
        plan.intent != PlanIntent.CODE_REVIEW
        or plan.requires_clarification
        or not plan.steps
        or any(
            step.tool != PlanTool.WORKER_REVIEW
            or step.worker_hint not in REVIEW_PROVIDERS
            or step.project_id != str(project_id)
            or len(step.instruction.encode("utf-8")) > MAX_INSTRUCTION_BYTES
            for step in plan.steps
        )
        or not goal.strip()
        or len(goal.encode("utf-8")) > MAX_INSTRUCTION_BYTES
        or not 1 <= len(idempotency_key) <= 128
        or not idempotency_key.strip()
        or len(fact_names) > MAX_FACTS
        or len(set(fact_names)) != len(fact_names)
    ):
        raise ValueError("The review workflow has an invalid goal, scope, or plan.")
    proposed = {step.id: step for step in plan.steps}
    graph = {step.id: step.depends_on for step in plan.steps}
    order = tuple(TopologicalSorter(graph).static_order())
    ordinals = {step_id: ordinal for ordinal, step_id in enumerate(order)}
    definitions = [
        (
            proposed[step_id].worker_hint.value,
            proposed[step_id].instruction,
            sorted(ordinals[parent] for parent in graph[step_id]),
        )
        for step_id in order
    ]

    with sqlite_write_session(engine) as session:
        existing = session.scalar(
            select(Task).where(Task.idempotency_key == idempotency_key)
        )
        if existing is not None:
            stored = list(
                session.scalars(
                    select(TaskStep)
                    .where(TaskStep.task_id == existing.id)
                    .order_by(TaskStep.ordinal)
                )
            )
            if (
                existing.requested_worker != REVIEW_WORKER
                or existing.project_id != project_id
                or existing.goal != goal
                or set(existing.review_facts or {}) != set(fact_names)
                or [(row.worker, row.instruction, row.depends_on) for row in stored]
                != definitions
            ):
                raise ValueError("The review idempotency key is already in use.")
            return existing.id

        project = session.get(Project, project_id)
        if project is None or not project.active:
            raise ValueError("The review project is unavailable.")
        facts = {}
        for name in sorted(fact_names):
            row = session.get(ProjectFact, (project_id, name))
            if row is None:
                raise ValueError("A selected review fact is unavailable.")
            facts[name] = row.value
        now = datetime.now(UTC)
        task = Task(
            goal=goal,
            idempotency_key=idempotency_key,
            project_id=project_id,
            requested_worker=REVIEW_WORKER,
            state=TaskState.QUEUED,
            review_facts=facts,
            created_at=now,
        )
        session.add(task)
        session.flush()
        append_task_event(session, task, now)
        apply_task_event(session, task, TransitionEvent.START_PLANNING, now)
        session.add_all(
            TaskStep(
                task_id=task.id,
                ordinal=ordinal,
                worker=worker,
                tool=PlanTool.WORKER_REVIEW,
                instruction=instruction,
                depends_on=dependencies,
                state=TaskState.QUEUED,
            )
            for ordinal, (worker, instruction, dependencies) in enumerate(definitions)
        )
        apply_task_event(session, task, TransitionEvent.PLAN_READY, now)
        return task.id
