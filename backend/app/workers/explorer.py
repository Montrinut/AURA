"""Prepare and dispatch one approved operation to the interactive helper."""

import asyncio
import json
import re
import subprocess
import sys
from pathlib import Path
from time import monotonic, sleep
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.db.models import Approval
from app.security.approvals import ApprovalService, ApprovalStatus, ExecutionChecks
from app.security.policy import (
    EXPLORER_ACTIONS,
    EXPLORER_WORKER,
    ActionScope,
    ExplorerScope,
    PolicyDecision,
    evaluate,
)
from app.workers.base import (
    EventSink,
    ResultStatus,
    WorkerHealth,
    WorkerRequest,
    WorkerResult,
)

_ROOT = Path(__file__).resolve().parents[3]
_REQUESTS = {
    "open downloads": "open_downloads",
    "เปิด downloads": "open_downloads",
    "minimize downloads": "minimize_downloads",
    "ย่อหน้าต่าง downloads": "minimize_downloads",
}
_OPEN_PARAPHRASE = re.compile(
    r"(?:(?:could you|can you|would you|please) )?open "
    r"(?:(?:my|the) )?downloads(?: folder)?(?: for me)?(?: please)?[?.!]*"
    r"|(?:ช่วย\s*|ขอ\s*|รบกวน\s*)?เปิด\s*(?:โฟลเดอร์\s*)?(?:ดาวน์โหลด|downloads)"
    r"\s*(?:ให้หน่อย|หน่อย|ให้ที)?\s*(?:ครับ|ค่ะ|คะ)?[?.!]*"
)
_CONFIRMED = frozenset({"opened", "already_open", "minimized"})
_EXPECTED = {
    "open_downloads": {"opened", "already_open"},
    "minimize_downloads": {"minimized"},
}
_STATUSES = _CONFIRMED | {
    "preparing",
    "ready",
    "running",
    "busy",
    "unavailable",
    "not_enabled",
    "target_changed",
    "revoked",
    "unconfirmed",
}


def explorer_request(message: str) -> str | None:
    text = " ".join(message.casefold().split())
    exact = _REQUESTS.get(text)
    if exact is not None:
        return exact
    return "open_downloads" if _OPEN_PARAPHRASE.fullmatch(text) else None


def _helper(verb: str, task: UUID, operation: str) -> tuple[str, int | None]:
    if sys.platform != "win32" or operation not in EXPLORER_ACTIONS:
        return "unavailable", None
    try:
        result = subprocess.run(
            [
                sys.executable,
                "-E",
                "-s",
                "-m",
                "desktop_helper",
                "--explorer",
                verb,
                str(task),
                operation,
            ],
            cwd=_ROOT,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=4,
            check=True,
            shell=False,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if not 1 <= len(result.stdout) <= 256:
            return "unavailable", None
        reply = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError, RecursionError):
        return "unavailable", None
    if (
        not isinstance(reply, dict)
        or type(reply.get("version")) is not int
        or reply["version"] != 1
        or not isinstance(reply.get("status"), str)
        or reply["status"] not in _STATUSES
    ):
        return "unavailable", None
    handle = reply.get("window")
    if handle is not None and (type(handle) is not int or not 0 < handle <= 0xFFFFFFFF):
        return "unavailable", None
    return reply["status"], handle


def propose(task: UUID, operation: str) -> tuple[ActionScope | None, str]:
    deadline = monotonic() + 4
    status, window = _helper("preview", task, operation)
    while status == "preparing" and monotonic() < deadline:
        sleep(0.12)
        status, window = _helper("state", task, operation)
    if status != "ready":
        return None, "unavailable" if status == "preparing" else status
    scope = ActionScope(
        task,
        EXPLORER_WORKER,
        operation,
        EXPLORER_WORKER,
        explorer=ExplorerScope(window),
    )
    if evaluate(scope) != PolicyDecision.REQUIRE_APPROVAL:
        return None, "target_changed"
    return scope, status


class ExplorerWorker:
    name = EXPLORER_WORKER
    is_mock = False

    def __init__(self, engine: Engine, approvals: ApprovalService) -> None:
        self._engine = engine
        self._approvals = approvals
        self._active: dict[UUID, str] = {}

    async def health(self) -> WorkerHealth:
        return (
            WorkerHealth.UNKNOWN
            if sys.platform == "win32"
            else WorkerHealth.UNAVAILABLE
        )

    async def cancel(self, task_id: UUID) -> None:
        if operation := self._active.get(task_id):
            await asyncio.to_thread(_helper, "cancel", task_id, operation)

    def _approved(self, task: UUID) -> tuple[UUID, ActionScope] | None:
        with Session(self._engine) as session:
            row = session.scalar(
                select(Approval).where(
                    Approval.task_id == task,
                    Approval.status == ApprovalStatus.APPROVED,
                )
            )
            if row is None:
                return None
            action, target = (
                row.scope_json.get("action"),
                row.scope_json.get("explorer"),
            )
            if not isinstance(action, str) or not isinstance(target, dict):
                return None
            scope = ActionScope(
                task,
                EXPLORER_WORKER,
                action,
                EXPLORER_WORKER,
                explorer=ExplorerScope(target.get("window")),
            )
            if (
                evaluate(scope) != PolicyDecision.REQUIRE_APPROVAL
                or scope.payload() != row.scope_json
            ):
                return None
            return row.id, scope

    async def run(self, request: WorkerRequest, emit: EventSink) -> WorkerResult:
        approved = await asyncio.to_thread(self._approved, request.task_id)
        if approved is None or request.lease_id is None:
            return _result("revoked")
        return await self.dispatch_approved(request, *approved)

    async def dispatch_approved(
        self, request: WorkerRequest, approval: UUID, scope: ActionScope
    ) -> WorkerResult:
        target = scope.explorer
        if target is None or request.lease_id is None:
            return _result("revoked")
        self._active[request.task_id] = scope.action
        try:
            status, window = await asyncio.to_thread(
                _helper, "state", request.task_id, scope.action
            )
            if status != "ready" or window != target.window:
                return _result("target_changed")
            if not await asyncio.to_thread(
                self._approvals.authorize,
                scope,
                lease_id=request.lease_id,
                approval_id=approval,
                checks=ExecutionChecks(verified_desktop_ticket=True),
            ):
                return _result("revoked")
            status, window = await asyncio.to_thread(
                _helper, "run", request.task_id, scope.action
            )
            deadline = asyncio.get_running_loop().time() + min(
                request.timeout_seconds, 10
            )
            while status == "running" and asyncio.get_running_loop().time() < deadline:
                await asyncio.sleep(0.15)
                status, window = await asyncio.to_thread(
                    _helper, "state", request.task_id, scope.action
                )
            if status in {"running", "unavailable"}:
                await self.cancel(request.task_id)
                return _result("unconfirmed")
            if status in _CONFIRMED and (
                window != target.window or status not in _EXPECTED[scope.action]
            ):
                return _result("unconfirmed")
            return _result(status)
        finally:
            self._active.pop(request.task_id, None)


def _result(status: str) -> WorkerResult:
    confirmed = status in _CONFIRMED
    return WorkerResult(
        ResultStatus.SUCCEEDED if confirmed else ResultStatus.FAILED,
        "Explorer result verified."
        if confirmed
        else "Explorer action was not verified.",
        False,
        None if confirmed else f"explorer_{status}",
        {"steps": [{"tool": "explorer", "output": {"status": status}}]},
    )
