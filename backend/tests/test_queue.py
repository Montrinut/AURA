import asyncio
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.engine import DATABASE_FILENAME, create_sqlite_engine
from app.db.models import SessionRecord, Task
from app.execution.events import read_task_events
from app.execution.queue import LeaseLostError, TaskQueue, WorkerPool
from app.execution.state_machine import TERMINAL_STATES, TaskState, TransitionEvent
from app.main import create_app


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 20, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def migration_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Config, Path]:
    data_dir = tmp_path / "runtime"
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "profile"))
    monkeypatch.setenv("AURA_DATA_DIR", str(data_dir))
    monkeypatch.delenv("AURA_HOST", raising=False)
    monkeypatch.delenv("AURA_PORT", raising=False)
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    return config, data_dir / DATABASE_FILENAME


@pytest.fixture
def database(migration_environment: tuple[Config, Path]) -> Iterator[Engine]:
    config, path = migration_environment
    command.upgrade(config, "head")
    engine = create_sqlite_engine(path)
    try:
        yield engine
    finally:
        engine.dispose()


def ready(queue: TaskQueue, key: str, *, priority: int = 0) -> Task:
    task = queue.enqueue(goal=key, idempotency_key=key, priority=priority)
    queue.advance(task.id, TransitionEvent.START_PLANNING)
    return queue.advance(task.id, TransitionEvent.PLAN_READY)


def test_duplicate_enqueue_returns_persisted_task(database: Engine) -> None:
    task = TaskQueue(database).enqueue(goal="original", idempotency_key="request")
    duplicate = TaskQueue(database).enqueue(
        goal="replacement", idempotency_key="request"
    )
    assert duplicate.id == task.id
    assert duplicate.goal == "original"
    with Session(database) as session:
        assert session.scalar(select(func.count()).select_from(Task)) == 1
        assert [event.type for event in read_task_events(session, task.id)] == [
            "task.created"
        ]


def test_concurrent_duplicate_creates_only_one_task_and_event(database: Engine) -> None:
    barrier = Barrier(2, timeout=5)

    def enqueue() -> Task:
        barrier.wait()
        return TaskQueue(database).enqueue(goal="fixture", idempotency_key="shared")

    with ThreadPoolExecutor(max_workers=2) as workers:
        first, second = [workers.submit(enqueue) for _ in range(2)]
        task_id = first.result().id
        assert second.result().id == task_id

    with Session(database) as session:
        assert session.scalar(select(func.count()).select_from(Task)) == 1
        assert len(read_task_events(session, task_id)) == 1


def test_ready_tasks_sort_by_priority_and_age(database: Engine) -> None:
    clock = Clock()
    queue = TaskQueue(database, clock=clock)
    first = ready(queue, "first")
    clock.now += timedelta(seconds=1)
    second = ready(queue, "second")
    high = ready(queue, "urgent", priority=1)
    queue.enqueue(goal="pending", idempotency_key="pending")

    assert [task.id for task in queue.ready_tasks()] == [high.id, first.id, second.id]
    assert [task.id for task in queue.ready_tasks(limit=1)] == [high.id]


def test_one_lease_per_pool_under_concurrent_claims(database: Engine) -> None:
    queue = TaskQueue(database)
    tasks = [ready(queue, f"candidate-{index}") for index in range(3)]
    barrier = Barrier(2, timeout=5)

    def claim(task: Task) -> Task | None:
        barrier.wait()
        return TaskQueue(database).claim(task.id, WorkerPool.CLOUD)

    with ThreadPoolExecutor(max_workers=2) as workers:
        futures = [workers.submit(claim, task) for task in tasks[:2]]
        winners = [
            claimed for future in futures if (claimed := future.result()) is not None
        ]
    assert len(winners) == 1
    cloud = winners[0]
    assert cloud.lease_pool == WorkerPool.CLOUD
    assert cloud.lease_id is not None
    local = queue.claim(tasks[2].id, WorkerPool.LOCAL)
    assert local is not None and local.lease_id is not None

    remaining = next(task for task in tasks[:2] if task.id != cloud.id)
    assert queue.claim(remaining.id, WorkerPool.CLOUD) is None
    assert queue.claim(remaining.id, WorkerPool.LOCAL) is None
    queue.advance(cloud.id, TransitionEvent.START_VERIFYING, lease_id=cloud.lease_id)
    done = queue.advance(cloud.id, TransitionEvent.SUCCEED, lease_id=cloud.lease_id)
    assert done.lease_id is done.lease_pool is done.lease_expires_at is None
    assert queue.claim(remaining.id, WorkerPool.CLOUD) is not None


def test_expiry_is_detected_and_fences_late_worker_updates(database: Engine) -> None:
    clock = Clock()
    queue = TaskQueue(database, clock=clock, lease_duration=timedelta(seconds=10))
    task = ready(queue, "first")
    other = ready(queue, "second")
    lease = queue.claim(task.id, WorkerPool.LOCAL)
    assert lease is not None and lease.lease_id is not None
    lease_id = lease.lease_id

    clock.now += timedelta(seconds=8)
    renewed = queue.renew(task.id, lease_id)
    assert renewed == clock.now + timedelta(seconds=10)
    clock.now += timedelta(seconds=2)
    assert queue.expire_leases() == ()
    with pytest.raises(LeaseLostError):
        queue.advance(task.id, TransitionEvent.START_VERIFYING, lease_id=uuid4())

    clock.now = renewed
    with pytest.raises(LeaseLostError):
        queue.renew(task.id, lease_id)
    with pytest.raises(LeaseLostError):
        queue.advance(task.id, TransitionEvent.START_VERIFYING, lease_id=lease_id)
    assert queue.claim(other.id, WorkerPool.LOCAL) is None
    assert queue.expire_leases() == (task.id,)
    assert queue.expire_leases() == ()
    assert queue.claim(other.id, WorkerPool.LOCAL) is not None

    with Session(database) as session:
        stored = session.get_one(Task, task.id)
        assert stored.state == TaskState.INTERRUPTED
        assert stored.lease_id is stored.lease_pool is stored.lease_expires_at is None
        last_event = read_task_events(session, task.id)[-1]
        assert last_event.payload_json["reason"] == "lease_expired"
    assert queue.claim(task.id, WorkerPool.CLOUD) is None


def test_host_can_request_cancellation_while_lease_remains_held(
    database: Engine,
) -> None:
    queue = TaskQueue(database)
    task = ready(queue, "first")
    next_task = ready(queue, "next")
    lease = queue.claim(task.id, WorkerPool.CLOUD)
    assert lease is not None and lease.lease_id is not None

    task = queue.advance(task.id, TransitionEvent.REQUEST_CANCEL)
    assert task.state == TaskState.CANCEL_REQUESTED
    assert task.lease_id == lease.lease_id
    assert queue.claim(next_task.id, WorkerPool.CLOUD) is None
    with pytest.raises(LeaseLostError):
        queue.advance(task.id, TransitionEvent.CONFIRM_CANCEL)
    task = queue.advance(
        task.id, TransitionEvent.CONFIRM_CANCEL, lease_id=lease.lease_id
    )
    assert task.state == TaskState.CANCELLED
    assert queue.claim(next_task.id, WorkerPool.CLOUD) is not None


def test_event_failure_rolls_back_task_and_lease_writes(database: Engine) -> None:
    queue = TaskQueue(database)
    task = ready(queue, "first")
    with database.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TRIGGER reject_fixture_event BEFORE INSERT ON task_events "
            "BEGIN SELECT RAISE(ABORT, 'fixture event rejected'); END"
        )
    with pytest.raises(IntegrityError, match="fixture event rejected"):
        queue.enqueue(goal="fixture", idempotency_key="new")
    with pytest.raises(IntegrityError, match="fixture event rejected"):
        queue.claim(task.id, WorkerPool.LOCAL)

    with Session(database) as session:
        assert session.scalar(select(func.count()).select_from(Task)) == 1
        current = session.get_one(Task, task.id)
        assert current.state == TaskState.READY
        assert (
            current.lease_id is current.lease_pool is current.lease_expires_at is None
        )
        assert len(read_task_events(session, task.id)) == 3


def test_events_resume_after_exclusive_cursor_and_remain_task_scoped(
    database: Engine,
) -> None:
    queue = TaskQueue(database)
    first = queue.enqueue(goal="first", idempotency_key="first")
    second = queue.enqueue(goal="second", idempotency_key="second")
    queue.advance(first.id, TransitionEvent.START_PLANNING)
    queue.advance(first.id, TransitionEvent.PLAN_READY)

    with Session(database) as session:
        initial = read_task_events(session, first.id, limit=1)
        assert len(initial) == 1 and initial[0].type == "task.created"
        middle = read_task_events(session, second.id)
        resumed = read_task_events(session, first.id, after_id=initial[0].id)
        assert len(resumed) == 2
        assert initial[0].id < middle[0].id < resumed[0].id < resumed[1].id
        assert [event.payload_json["state"] for event in resumed] == [
            "PLANNING",
            "READY",
        ]
        assert read_task_events(session, first.id, after_id=resumed[-1].id) == []


def test_startup_interrupts_all_nonterminal_tasks_and_does_not_rerun(
    database: Engine, migration_environment: tuple[Config, Path]
) -> None:
    _, path = migration_environment
    queue = TaskQueue(database)
    claimed = queue.claim(ready(queue, "leased").id, WorkerPool.CLOUD)
    assert claimed is not None
    expected = {state for state in TaskState if state not in TERMINAL_STATES}
    with Session(database) as session, session.begin():
        session.add_all(
            [Task(goal=state.value, state=state.value) for state in TaskState]
        )
        session.flush()
        original_states = dict(session.execute(select(Task.id, Task.state)).all())

    async def start() -> None:
        application = create_app(Settings(data_dir=path.parent))
        async with application.router.lifespan_context(application):
            assert application.state.queue.ready_tasks() == []

    asyncio.run(start())
    asyncio.run(start())

    with Session(database) as session:
        for task in session.scalars(select(Task)):
            original = TaskState(original_states[task.id])
            recovery_events = [
                event
                for event in read_task_events(session, task.id)
                if event.payload_json.get("reason") == "startup_recovery"
            ]
            if original in expected:
                assert task.state == TaskState.INTERRUPTED
                assert task.lease_pool is None
                assert len(recovery_events) == 1
            else:
                assert task.state == original
                assert recovery_events == []


def test_migration_preserves_baseline_tasks_events_and_sessions(
    migration_environment: tuple[Config, Path],
) -> None:
    config, path = migration_environment
    command.upgrade(config, "0001")
    engine = create_sqlite_engine(path)
    task_id = uuid4()
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO tasks (id, goal, requested_worker, state, priority) "
                "VALUES (?, 'previous task', 'auto', 'READY', 0)",
                (task_id.hex,),
            )
            connection.exec_driver_sql(
                "INSERT INTO task_events (task_id, type, payload_json) VALUES (?, 'task.created', '{}')",
                (task_id.hex,),
            )
        with Session(engine) as session, session.begin():
            session.add(
                SessionRecord(
                    token_hash="f" * 64, expires_at=datetime(2026, 12, 21, tzinfo=UTC)
                )
            )
        command.upgrade(config, "head")
        command.check(config)
        with Session(engine) as session:
            assert session.get_one(Task, task_id).idempotency_key is None
            assert len(read_task_events(session, task_id)) == 1
            assert session.scalar(select(func.count()).select_from(SessionRecord)) == 1
    finally:
        engine.dispose()
