import asyncio
import sys
from collections.abc import Iterator
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import psutil
import pytest
from anyio import create_task_group, fail_after, sleep
from mcp import StdioServerParameters
from mcp.client import stdio
from pydantic import ValidationError
from sqlalchemy.engine import Engine

from app.config import McpSettings
from app.db.engine import create_sqlite_engine
from app.db.models import Approval, Base, Task
from app.execution.queue import TaskQueue, WorkerPool
from app.execution.state_machine import TransitionEvent
from app.security.approvals import ApprovalService, DecisionOutcome
from app.tools import mcp_client
from app.tools.mcp_client import FixtureInput
from app.tools.registry import ToolNotRegisteredError, ToolRegistry

PING = FixtureInput(value="ping")
FAKE = Path(__file__).parent / "fixtures" / "mcp_stdio_server.py"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    database = create_sqlite_engine(tmp_path / "mcp.db")
    Base.metadata.create_all(database)
    try:
        yield database
    finally:
        database.dispose()


@pytest.fixture
def process_ids(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    spawned: list[int] = []
    start_process = stdio._create_platform_compatible_process

    async def record_process(*args, **kwargs):
        process = await start_process(*args, **kwargs)
        spawned.append(process.pid)
        return process

    monkeypatch.setattr(stdio, "_create_platform_compatible_process", record_process)
    return spawned


def use_fake(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mode: str) -> Path:
    called = tmp_path / "called"
    parameters = StdioServerParameters(
        command=sys.executable,
        args=[
            "-E", "-s", "-c",
            "import runpy, sys; runpy.run_path(sys.argv[1], run_name='__main__')",
            str(FAKE), mode, str(called),
        ],
        cwd=FAKE.parents[2],
    )
    monkeypatch.setattr(mcp_client, "_parameters", lambda: parameters)
    return called


def start_task(queue: TaskQueue) -> Task:
    task = queue.enqueue(goal="Synthetic echo", idempotency_key=str(uuid4()))
    queue.advance(task.id, TransitionEvent.START_PLANNING)
    queue.advance(task.id, TransitionEvent.PLAN_READY)
    claimed = queue.claim(task.id, WorkerPool.LOCAL)
    assert claimed is not None and claimed.lease_id is not None
    return claimed


def approve(registry: ToolRegistry, service: ApprovalService, task: Task) -> Approval:
    approval = service.request(registry.mcp_fixture_scope(task.id, PING))
    assert approval is not None
    assert service.decide(
        approval.id, approval.scope_hash, approve=True
    ) == DecisionOutcome.APPROVED
    return approval


@pytest.mark.anyio
async def test_disabled_fixture_cannot_start_or_expand_the_catalog(
    engine: Engine, process_ids: list[int]
) -> None:
    registry = ToolRegistry(engine, ApprovalService(engine))
    assert await registry.mcp_health() == "not_configured"
    reply = await registry.run_mcp_fixture(
        PING, task_id=uuid4(), lease_id=uuid4(), approval_id=uuid4()
    )
    assert reply.status == "not_configured"
    with pytest.raises(ToolNotRegisteredError):
        registry.mcp_fixture_scope(uuid4(), PING)
    with pytest.raises(ValidationError):
        FixtureInput.model_validate({"value": "arbitrary"})
    assert not process_ids


@pytest.mark.anyio
async def test_bundled_server_requires_exact_one_use_approval(
    engine: Engine, process_ids: list[int]
) -> None:
    service = ApprovalService(engine)
    registry = ToolRegistry(engine, service, McpSettings(fixture_enabled=True))
    task = start_task(TaskQueue(engine, lease_duration=timedelta(minutes=2)))
    assert task.lease_id is not None
    assert await registry.mcp_health() == "ready"
    assert all("mcp" not in tool.value for tool in registry.tools)
    approval = approve(registry, service, task)
    call = {"task_id": task.id, "lease_id": task.lease_id, "approval_id": approval.id}
    assert (await registry.run_mcp_fixture(FixtureInput(value="pong"), **call)).status == "denied"
    assert (await registry.run_mcp_fixture(PING, **{**call, "lease_id": uuid4()})).status == "denied"
    response = await registry.run_mcp_fixture(PING, **call)
    assert response.status == "ready" and response.output is not None
    assert response.output.echoed == "ping"
    assert (await registry.run_mcp_fixture(PING, **call)).status == "denied"
    assert len(process_ids) == 5 and not any(psutil.pid_exists(pid) for pid in process_ids)


@pytest.mark.anyio
@pytest.mark.parametrize("expire", ["approval", "lease", "missing"])
async def test_expired_or_missing_authority_never_calls_the_server(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, expire: str
) -> None:
    called = use_fake(monkeypatch, tmp_path, "normal")
    now = datetime(2026, 12, 30, tzinfo=UTC)

    def clock() -> datetime:
        return now

    service = ApprovalService(engine, clock=clock)
    queue = TaskQueue(engine, clock=clock, lease_duration=timedelta(hours=1))
    registry = ToolRegistry(engine, service, McpSettings(fixture_enabled=True))
    task = start_task(queue)
    assert task.lease_id is not None and task.lease_expires_at is not None
    approval = approve(registry, service, task)
    if expire == "approval":
        now = approval.expires_at
    elif expire == "lease":
        # Renew approval at the future lease boundary so only the lease is expired.
        now = task.lease_expires_at
        approval = approve(registry, service, task)
    reply = await registry.run_mcp_fixture(
        PING, task_id=task.id, lease_id=task.lease_id,
        approval_id=uuid4() if expire == "missing" else approval.id,
    )
    assert reply.status == "denied" and not called.exists()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("mode", "expected", "invoked"),
    [
        ("changed-input", "unsupported", False),
        ("changed-output", "unsupported", False),
        ("unknown-tool", "unsupported", False),
        ("paginated", "unsupported", False),
        ("bad-result", "invalid_result", True),
        ("unstructured", "invalid_result", True),
        ("failure", "unavailable", True),
        ("slow", "timeout", True),
    ],
)
async def test_fixture_failure_modes_reap_the_process(
    mode: str, expected: str, invoked: bool, engine: Engine, tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch, process_ids: list[int],
) -> None:
    called = use_fake(monkeypatch, tmp_path, mode)
    service = ApprovalService(engine)
    registry = ToolRegistry(
        engine, service, McpSettings(fixture_enabled=True, timeout_seconds=3)
    )
    task = start_task(TaskQueue(engine))
    approval = approve(registry, service, task)
    assert task.lease_id is not None
    reply = await registry.run_mcp_fixture(
        PING, task_id=task.id, lease_id=task.lease_id, approval_id=approval.id
    )
    assert reply.status == expected and reply.output is None
    assert called.exists() is invoked
    assert len(process_ids) == 1 and not psutil.pid_exists(process_ids[0])


@pytest.mark.anyio
@pytest.mark.parametrize("native_cancel", [False, True], ids=["scope", "asyncio-task"])
async def test_cancellation_while_call_is_in_flight_reaps_the_process(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    process_ids: list[int], native_cancel: bool,
) -> None:
    called = use_fake(monkeypatch, tmp_path, "slow")
    service = ApprovalService(engine)
    registry = ToolRegistry(
        engine, service, McpSettings(fixture_enabled=True, timeout_seconds=10)
    )
    task = start_task(TaskQueue(engine))
    approval = approve(registry, service, task)
    lease = task.lease_id
    assert lease is not None

    async def invoke() -> None:
        await registry.run_mcp_fixture(
            PING, task_id=task.id, lease_id=lease, approval_id=approval.id
        )
        pytest.fail("Cancellation should propagate to the caller")

    async def wait_for_call() -> None:
        with fail_after(7):
            while not called.exists():
                await sleep(0.05)

    if native_cancel:
        running = asyncio.create_task(invoke())
        try:
            await wait_for_call()
        finally:
            running.cancel()
            with suppress(asyncio.CancelledError):
                await running
    else:
        async with create_task_group() as group:
            group.start_soon(invoke)
            await wait_for_call()
            group.cancel_scope.cancel()
    assert len(process_ids) == 1 and not psutil.pid_exists(process_ids[0])
