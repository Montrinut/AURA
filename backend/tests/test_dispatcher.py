import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.engine import DATABASE_FILENAME, create_sqlite_engine
from app.db.models import Task, TaskEvent
from app.execution.dispatcher import Dispatcher
from app.execution.events import read_task_events
from app.execution.queue import TaskQueue
from app.execution.state_machine import TaskState, TransitionEvent
from app.main import create_app
from app.workers.mock import MockOutcome, MockWorker


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[Engine, Path]]:
    directory = tmp_path / "data"
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "profile"))
    monkeypatch.setenv("AURA_DATA_DIR", str(directory))
    monkeypatch.delenv("AURA_HOST", raising=False)
    monkeypatch.delenv("AURA_PORT", raising=False)
    command.upgrade(
        Config(str(Path(__file__).resolve().parents[1] / "alembic.ini")), "head"
    )
    engine = create_sqlite_engine(directory / DATABASE_FILENAME)
    try:
        yield engine, directory
    finally:
        engine.dispose()


def ready(
    queue: TaskQueue,
    key: str = "fixture",
    *,
    worker: str = "auto",
    priority: int = 0,
    deadline: datetime | None = None,
) -> Task:
    task = queue.enqueue(
        goal="Mock fixture",
        idempotency_key=key,
        requested_worker=worker,
        priority=priority,
        deadline=deadline,
    )
    queue.advance(task.id, TransitionEvent.START_PLANNING)
    return queue.advance(task.id, TransitionEvent.PLAN_READY)


@asynccontextmanager
async def dispatching(dispatcher: Dispatcher) -> AsyncIterator[None]:
    stop = asyncio.Event()
    loop = asyncio.create_task(dispatcher.run(stop))
    try:
        yield
    finally:
        stop.set()
        await asyncio.wait_for(loop, timeout=5)


async def wait_for_state(queue: TaskQueue, task_id: UUID, state: TaskState) -> Task:
    async with asyncio.timeout(5):
        while True:
            task = await asyncio.to_thread(queue.get, task_id)
            if task.state == state:
                return task
            await asyncio.sleep(0.01)


def task_events(engine: Engine, task_id: UUID) -> list[TaskEvent]:
    with Session(engine) as session:
        return read_task_events(session, task_id)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("outcome", "state", "result_status"),
    [
        (MockOutcome.SUCCESS, TaskState.SUCCEEDED, "succeeded"),
        (MockOutcome.ERROR, TaskState.FAILED, "failed"),
    ],
)
async def test_mock_events_and_results_are_persisted(
    database: tuple[Engine, Path],
    outcome: MockOutcome,
    state: TaskState,
    result_status: str,
) -> None:
    engine, _ = database
    queue = TaskQueue(engine)
    other = ready(queue, "unavailable-worker", worker="ollama", priority=10)
    task = ready(queue)
    dispatcher = Dispatcher(
        queue, MockWorker(outcome=outcome, step_delay=0), poll_interval=0.01
    )

    async with dispatching(dispatcher):
        await wait_for_state(queue, task.id, state)

    events = task_events(engine, task.id)
    progress = [event.payload_json for event in events if event.type == "task.progress"]
    expected = [25, 50, 75, 100] if outcome is MockOutcome.SUCCESS else [25, 50, 75]
    assert [event["percent"] for event in progress] == expected
    assert all(event["mock"] is True for event in progress)
    assert events[-1].payload_json["result"]["mock"] is True
    assert events[-1].payload_json["result"]["status"] == result_status
    if outcome is MockOutcome.SUCCESS:
        assert events[-2].payload_json["state"] == TaskState.VERIFYING
    assert queue.get(other.id).state == TaskState.READY


@pytest.mark.anyio
async def test_cancel_active_mock_stops_emission_before_terminal_state(
    database: tuple[Engine, Path],
) -> None:
    engine, _ = database
    queue = TaskQueue(engine)
    task = ready(queue)
    mock = MockWorker(outcome=MockOutcome.TIMEOUT, step_delay=0.02)
    dispatcher = Dispatcher(queue, mock, poll_interval=0.01, default_timeout=3)

    async with dispatching(dispatcher):
        await wait_for_state(queue, task.id, TaskState.RUNNING)
        async with asyncio.timeout(3):
            while not any(
                event.type == "task.progress"
                for event in await asyncio.to_thread(task_events, engine, task.id)
            ):
                await asyncio.sleep(0.01)
        assert (await dispatcher.cancel(task.id)).state == TaskState.CANCEL_REQUESTED
        cancelled = await wait_for_state(queue, task.id, TaskState.CANCELLED)
        assert cancelled.lease_id is None

    events = task_events(engine, task.id)
    cancel_request = next(
        event.id
        for event in events
        if event.type == "task.updated"
        and event.payload_json["state"] == TaskState.CANCEL_REQUESTED
    )
    assert not any(
        event.type == "task.progress" and event.id > cancel_request for event in events
    )
    assert events[-1].payload_json["result"]["status"] == "cancelled"
    assert events[-1].payload_json["result"]["mock"] is True


@pytest.mark.anyio
async def test_timeout_stops_mock_and_persists_timed_out_result(
    database: tuple[Engine, Path],
) -> None:
    engine, _ = database
    queue = TaskQueue(engine)
    task = ready(queue)
    dispatcher = Dispatcher(
        queue,
        MockWorker(outcome=MockOutcome.TIMEOUT, step_delay=0),
        poll_interval=0.01,
        default_timeout=0.15,
    )
    async with dispatching(dispatcher):
        timed_out = await wait_for_state(queue, task.id, TaskState.TIMED_OUT)
        assert timed_out.lease_id is None

    result = task_events(engine, task.id)[-1].payload_json["result"]
    assert result["mock"] is True
    assert result["status"] == "timed_out"
    assert result["error_code"] == "timeout"


@pytest.mark.anyio
async def test_deadline_in_past_times_out_without_running_worker(
    database: tuple[Engine, Path],
) -> None:
    engine, _ = database
    queue = TaskQueue(engine)
    task = ready(queue, deadline=datetime.now(UTC) - timedelta(seconds=1))
    worker = MockWorker()
    with patch.object(worker, "run", wraps=worker.run) as run:
        async with dispatching(Dispatcher(queue, worker, poll_interval=0.01)):
            await wait_for_state(queue, task.id, TaskState.TIMED_OUT)
        run.assert_not_awaited()


@pytest.mark.anyio
async def test_cancel_idle_task_without_claiming_lease(
    database: tuple[Engine, Path],
) -> None:
    engine, _ = database
    queue = TaskQueue(engine)
    task = ready(queue)
    dispatcher = Dispatcher(queue, MockWorker())

    response = await dispatcher.cancel(task.id)
    assert response.state == TaskState.CANCELLED
    assert (await dispatcher.cancel(task.id)).state == TaskState.CANCELLED
    assert response.lease_id is None
    events = task_events(engine, task.id)
    assert [event.payload_json["state"] for event in events][-2:] == [
        "CANCEL_REQUESTED",
        "CANCELLED",
    ]


@pytest.mark.anyio
async def test_running_job_renews_lease_then_finishes(
    database: tuple[Engine, Path],
) -> None:
    engine, _ = database
    queue = TaskQueue(engine, lease_duration=timedelta(seconds=0.6))
    task = ready(queue)
    dispatcher = Dispatcher(queue, MockWorker(step_delay=0.25), poll_interval=0.02)
    with patch.object(queue, "renew", wraps=queue.renew) as renew:
        async with dispatching(dispatcher):
            await wait_for_state(queue, task.id, TaskState.SUCCEEDED)
        assert renew.call_count >= 1


@pytest.mark.anyio
async def test_dispatcher_shutdown_interrupts_running_work(
    database: tuple[Engine, Path],
) -> None:
    engine, _ = database
    queue = TaskQueue(engine)
    task = ready(queue)
    worker = MockWorker(outcome=MockOutcome.TIMEOUT, step_delay=0)

    async with dispatching(Dispatcher(queue, worker, poll_interval=0.01)):
        await wait_for_state(queue, task.id, TaskState.RUNNING)

    assert queue.get(task.id).state == TaskState.INTERRUPTED
    assert queue.get(task.id).lease_id is None
    assert (
        task_events(engine, task.id)[-1].payload_json["reason"] == "dispatcher_shutdown"
    )


@pytest.mark.anyio
async def test_backend_lifespan_runs_the_mock_dispatcher(
    database: tuple[Engine, Path],
) -> None:
    engine, directory = database
    queue = TaskQueue(engine)
    app = create_app(Settings(data_dir=directory))
    async with app.router.lifespan_context(app):
        task = ready(queue)
        await wait_for_state(queue, task.id, TaskState.SUCCEEDED)

    result = task_events(engine, task.id)[-1].payload_json["result"]
    assert result["mock"] is True
