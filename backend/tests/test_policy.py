from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.api.auth import CSRF_HEADER
from app.config import Settings
from app.db.engine import DATABASE_FILENAME, create_sqlite_engine
from app.db.models import Approval, AuditLog, Task
from app.execution.queue import TaskQueue, WorkerPool
from app.execution.state_machine import TransitionEvent
from app.main import create_app
from app.projects import register_project
from app.security.approvals import (
    ApprovalService,
    ApprovalStatus,
    DecisionOutcome,
    ExecutionChecks,
)
from app.security.policy import ActionScope, PolicyDecision, evaluate

DIGEST = sha256(b"fixture input").hexdigest()
CHECKS = ExecutionChecks(isolated_workspace=True, checkpoint_created=True)


class Clock:
    now = datetime(2026, 1, 1, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data = tmp_path / "runtime"
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "profile"))
    monkeypatch.setenv("AURA_DATA_DIR", str(data))
    command.upgrade(
        Config(str(Path(__file__).resolve().parents[1] / "alembic.ini")), "head"
    )
    return data


@pytest.fixture
def engine(database: Path):
    engine = create_sqlite_engine(database / DATABASE_FILENAME)
    try:
        yield engine
    finally:
        engine.dispose()


def start_task(queue: TaskQueue, pool: WorkerPool, **kwargs) -> Task:
    task = queue.enqueue(
        goal="Fixture",
        idempotency_key=str(uuid4()),
        requested_worker="fixture",
        **kwargs,
    )
    queue.advance(task.id, TransitionEvent.START_PLANNING)
    queue.advance(task.id, TransitionEvent.PLAN_READY)
    running = queue.claim(task.id, pool)
    assert running is not None and running.lease_id is not None
    return running


@pytest.mark.parametrize(
    "action",
    [
        "delete",
        "install",
        "email",
        "transaction",
        "shell",
        "admin",
        "credentials",
        "unknown",
    ],
)
def test_disabled_actions_are_denied_even_on_known_tools(action: str) -> None:
    assert (
        evaluate(ActionScope(uuid4(), "get_system_status", action, "local"))
        is PolicyDecision.DENY
    )


def test_policy_permits_only_known_tool_action_worker_and_scope() -> None:
    status = ActionScope(uuid4(), "get_system_status", "read", "local")
    assert evaluate(status) is PolicyDecision.ALLOW
    for invalid in (
        replace(status, tool="unknown"),
        replace(status, worker="auto"),
        replace(status, sensitive=True),
    ):
        assert evaluate(invalid) is PolicyDecision.DENY
    read = replace(status, tool="read_project_file", files=("file.txt",))
    assert evaluate(read) is PolicyDecision.DENY
    assert evaluate(replace(read, project_id=uuid4())) is PolicyDecision.ALLOW
    cloud = ActionScope(status.task_id, "cloud_worker", "share", "codex")
    assert evaluate(cloud) is PolicyDecision.DENY
    assert evaluate(replace(cloud, data=("raw prompt",))) is PolicyDecision.DENY
    assert evaluate(replace(cloud, data=(DIGEST,))) is PolicyDecision.REQUIRE_APPROVAL


def test_scope_binding_and_one_use_are_enforced_for_concurrent_attempts(
    engine: Engine, tmp_path: Path
) -> None:
    root = tmp_path / "project"
    root.mkdir()
    (root / "a.txt").write_text("a", encoding="utf-8")
    (root / "b.txt").write_text("b", encoding="utf-8")
    with Session(engine) as session, session.begin():
        project_id = register_project(session, name="Fixture", allowed_root=root).id
    clock = Clock()
    queue = TaskQueue(engine, clock=clock)
    task = start_task(queue, WorkerPool.CLOUD, project_id=project_id)
    lease = task.lease_id
    assert lease is not None
    service = ApprovalService(engine, clock=clock)
    scope = ActionScope(
        task.id, "cloud_worker", "share", "codex", project_id, ("a.txt",), (DIGEST,)
    )
    assert not service.authorize(scope, lease_id=lease, checks=CHECKS)
    approval = service.request(scope)
    assert approval is not None and len(approval.scope_hash) == 64
    assert (
        service.decide(approval.id, "0" * 64, approve=True)
        is DecisionOutcome.SCOPE_CHANGED
    )
    assert (
        service.decide(approval.id, approval.scope_hash, approve=True)
        is DecisionOutcome.APPROVED
    )
    assert not service.authorize(scope, lease_id=lease, approval_id=approval.id)
    changed = (
        replace(scope, task_id=uuid4()),
        replace(scope, action="read"),
        replace(scope, worker="claude"),
        replace(scope, files=("b.txt",)),
        replace(scope, data=("0" * 64,)),
        replace(scope, project_id=uuid4()),
    )
    for proposal in changed:
        assert not service.authorize(
            proposal, lease_id=lease, approval_id=approval.id, checks=CHECKS
        )
    assert not service.authorize(
        scope, lease_id=uuid4(), approval_id=approval.id, checks=CHECKS
    )

    def authorize() -> bool:
        return service.authorize(
            scope, lease_id=lease, approval_id=approval.id, checks=CHECKS
        )

    with ThreadPoolExecutor(max_workers=4) as executor:
        results = [executor.submit(authorize) for _ in range(4)]
        assert sum(result.result() for result in results) == 1
    with Session(engine) as session:
        stored = session.get(Approval, approval.id)
        assert stored is not None and stored.status == ApprovalStatus.CONSUMED
        entries = session.scalars(select(AuditLog)).all()
        assert [(row.action, row.outcome) for row in entries].count(
            ("policy.authorize", "allow")
        ) == 1
        assert ("approval.approve", "scope_changed") in [
            (row.action, row.outcome) for row in entries
        ]


@pytest.mark.parametrize("approve", [False, True])
def test_denied_and_expired_approvals_remain_blocked_and_audited(
    engine: Engine, approve: bool
) -> None:
    clock = Clock()
    queue = TaskQueue(engine, clock=clock, lease_duration=timedelta(minutes=20))
    task = start_task(queue, WorkerPool.CLOUD)
    assert task.lease_id is not None
    service = ApprovalService(engine, clock=clock)
    scope = ActionScope(task.id, "cloud_worker", "share", "claude", data=(DIGEST,))
    approval = service.request(scope)
    assert approval is not None
    outcome = service.decide(approval.id, approval.scope_hash, approve=approve)
    assert outcome == ("approved" if approve else "denied")
    if approve:
        clock.now = approval.expires_at
    assert not service.authorize(
        scope, lease_id=task.lease_id, approval_id=approval.id, checks=CHECKS
    )
    assert (
        service.decide(approval.id, approval.scope_hash, approve=True)
        is DecisionOutcome.UNAVAILABLE
    )
    with Session(engine) as session:
        stored = session.get(Approval, approval.id)
        assert stored is not None and stored.status == (
            "expired" if approve else "denied"
        )
        events = {
            (entry.action, entry.outcome) for entry in session.scalars(select(AuditLog))
        }
        assert ("policy.authorize", "deny") in events
        assert (
            ("approval.expire", "expired") in events
            if approve
            else ("approval.deny", "denied") in events
        )


def test_project_guard_and_separate_edit_and_apply_approval(
    engine: Engine, tmp_path: Path
) -> None:
    root = tmp_path / "project"
    root.mkdir()
    (root / "a.py").write_text("fixture", encoding="utf-8")
    with Session(engine) as session, session.begin():
        project = register_project(session, name="Fixture", allowed_root=root)
        project_id = project.id
    task = start_task(TaskQueue(engine), WorkerPool.LOCAL, project_id=project_id)
    assert task.lease_id is not None
    service = ApprovalService(engine)
    scope = ActionScope(
        task.id, "source_editor", "edit", "local", project_id, ("a.py",), (DIGEST,)
    )
    assert service.request(replace(scope, files=(r"..\a.py",))) is None
    assert service.request(replace(scope, files=(".env",))) is None
    approval = service.request(scope)
    assert approval is not None
    assert (
        service.decide(approval.id, approval.scope_hash, approve=True)
        is DecisionOutcome.APPROVED
    )
    assert not service.authorize(
        scope,
        lease_id=task.lease_id,
        approval_id=approval.id,
        checks=ExecutionChecks(isolated_workspace=True),
    )
    apply = replace(scope, tool="git", action="apply_diff")
    assert not service.authorize(
        apply, lease_id=task.lease_id, approval_id=approval.id, checks=CHECKS
    )
    assert service.authorize(
        scope, lease_id=task.lease_id, approval_id=approval.id, checks=CHECKS
    )
    read = replace(scope, tool="read_project_file", action="read", data=())
    assert service.authorize(read, lease_id=task.lease_id)
    (root / "a.py").unlink()
    assert not service.authorize(read, lease_id=task.lease_id)


def test_pending_expiry_and_task_cancellation_prevent_authorization(
    engine: Engine,
) -> None:
    clock = Clock()
    queue = TaskQueue(engine, clock=clock, lease_duration=timedelta(minutes=20))
    task = start_task(queue, WorkerPool.CLOUD)
    assert task.lease_id is not None
    service = ApprovalService(engine, clock=clock)
    scope = ActionScope(task.id, "cloud_worker", "share", "codex", data=(DIGEST,))
    pending = service.request(scope)
    assert pending is not None
    clock.now = pending.expires_at
    assert service.list_pending() == []
    assert (
        service.decide(pending.id, pending.scope_hash, approve=True)
        is DecisionOutcome.UNAVAILABLE
    )

    fresh = service.request(scope)
    assert fresh is not None
    assert (
        service.decide(fresh.id, fresh.scope_hash, approve=True)
        is DecisionOutcome.APPROVED
    )
    queue.request_cancel(task.id)
    assert not service.authorize(
        scope, lease_id=task.lease_id, approval_id=fresh.id, checks=CHECKS
    )
    with Session(engine) as session:
        missed = session.get(Approval, pending.id)
        assert missed is not None and missed.status == ApprovalStatus.EXPIRED
        blocked = session.get(Approval, fresh.id)
        assert blocked is not None and blocked.status == ApprovalStatus.APPROVED


@pytest.mark.anyio
async def test_approval_routes_require_session_csrf_and_displayed_hash(
    database: Path,
) -> None:
    app = create_app(Settings(data_dir=database))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app), base_url="https://aura.test"
        ) as client,
    ):
        base_url = "/api/v1/approvals"
        task = app.state.queue.enqueue(goal="Fixture", idempotency_key="approval")
        approval = app.state.approvals.request(
            ActionScope(task.id, "cloud_worker", "share", "codex", data=(DIGEST,))
        )
        assert approval is not None
        decision_url = f"{base_url}/{approval.id}/decision"
        body = {"decision": "approve", "scope_hash": approval.scope_hash}
        assert (await client.get(base_url)).status_code == 401
        assert (await client.post(decision_url, json=body)).status_code == 401
        pair = await client.post(
            "/api/v1/auth/pair", json={"code": app.state.auth.start_pairing()}
        )
        csrf = {CSRF_HEADER: pair.json()["csrf_token"]}
        listed = await client.get(base_url)
        assert listed.status_code == 200 and listed.json()[0]["scope_json"]["data"] == [
            DIGEST
        ]
        assert listed.json()[0]["scope_hash"] == approval.scope_hash
        assert (await client.post(decision_url, json=body)).status_code == 403
        assert (
            await client.post(
                decision_url, headers=csrf, json={**body, "scope_hash": "0" * 64}
            )
        ).status_code == 409
        decision = await client.post(decision_url, headers=csrf, json=body)
        assert decision.status_code == 200 and decision.json() == {"status": "approved"}
        assert (await client.get(base_url)).json() == []
        assert (
            await client.post(decision_url, headers=csrf, json=body)
        ).status_code == 409
