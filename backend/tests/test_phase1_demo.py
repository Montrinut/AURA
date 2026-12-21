import asyncio
import json
import os
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import uvicorn
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.auth import CSRF_HEADER
from app.config import Settings
from app.db.engine import DATABASE_FILENAME, create_sqlite_engine
from app.execution.queue import TaskQueue, WorkerPool
from app.execution.state_machine import TaskState
from app.main import create_app
from app.security.approvals import ApprovalService, DecisionOutcome

TASKS = "/api/v1/tasks"
APPROVALS = "/api/v1/approvals"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def demo_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    data = tmp_path / "demo"
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "profile"))
    monkeypatch.setenv("AURA_DATA_DIR", str(data))
    command.upgrade(
        Config(str(Path(__file__).resolve().parents[1] / "alembic.ini")), "head"
    )
    return Settings(data_dir=data)


@asynccontextmanager
async def run_demo_app(
    settings: Settings,
) -> AsyncIterator[tuple[FastAPI, AsyncClient]]:
    app = create_app(settings)
    if os.environ.get("AURA_TEST_LIVE_DEMO") != "1":
        async with (
            app.router.lifespan_context(app),
            AsyncClient(
                transport=ASGITransport(app=app), base_url="http://aura.test", timeout=5
            ) as client,
        ):
            yield app, client
        return

    # Optional real HTTP smoke test. Only bind to an ephemeral loopback port.
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(
            uvicorn.Config(app, log_level="warning", access_log=False)
        )
        loop = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(5):
                while not server.started:
                    if loop.done():
                        await loop
                        raise RuntimeError(
                            "The demo server stopped before it was ready."
                        )
                    await asyncio.sleep(0.025)
            async with AsyncClient(
                base_url=f"http://127.0.0.1:{listener.getsockname()[1]}", timeout=5
            ) as client:
                yield app, client
        finally:
            server.should_exit = True
            await asyncio.wait_for(loop, timeout=5)


async def pair(app: FastAPI, client: AsyncClient) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/pair", json={"code": app.state.auth.start_pairing()}
    )
    assert response.status_code == 200
    return {CSRF_HEADER: response.json()["csrf_token"]}


def demo_request(key: str) -> dict[str, object]:
    return {
        "message": "Phase 1 simulated task",
        "worker": "mock",
        "idempotency_key": key,
        "require_approval": True,
    }


async def submit(
    client: AsyncClient, csrf: dict[str, str], key: str
) -> tuple[str, dict[str, str]]:
    created = await client.post(TASKS, headers=csrf, json=demo_request(key))
    assert created.status_code == 202
    task_id = created.json()["task_id"]
    detail = await client.get(f"{TASKS}/{task_id}")
    assert detail.json()["state"] == "WAITING_APPROVAL"
    items = (await client.get(APPROVALS)).json()
    candidates = [approval for approval in items if approval["task_id"] == task_id]
    assert len(candidates) == 1 and candidates[0]["scope_json"]["worker"] == "mock"
    return task_id, candidates[0]


def events(text: str) -> list[tuple[str, dict[str, object]]]:
    frames = [frame.splitlines() for frame in text.strip().split("\n\n")]
    return [
        (frame[0][4:], json.loads(frame[2][6:]))
        for frame in frames
        if frame and frame[0].startswith("id: ")
    ]


@pytest.mark.parametrize("change", ["expired", "scope_changed"])
def test_demo_cannot_claim_a_stale_approval(
    demo_settings: Settings, change: str
) -> None:
    from sqlalchemy.orm import Session

    from app.db.models import Task

    engine = create_sqlite_engine(demo_settings.data_dir / DATABASE_FILENAME)
    now = datetime.now(UTC)

    def clock() -> datetime:
        return now

    try:
        queue = TaskQueue(engine, clock=clock)
        service = ApprovalService(engine, clock=clock)
        task = queue.enqueue(
            goal="Fixture",
            idempotency_key="fixture",
            prepare_mock=True,
            require_approval=True,
        )
        (approval,) = service.list_pending()
        assert (
            service.decide(approval.id, approval.scope_hash, approve=True)
            is DecisionOutcome.APPROVED
        )
        if change == "expired":
            now += timedelta(minutes=10)
        else:
            with Session(engine) as session, session.begin():
                stored = session.get(Task, task.id)
                assert stored is not None
                stored.goal = "Modified fixture"
        assert queue.claim(task.id, WorkerPool.LOCAL) is None
        assert queue.get(task.id).state == TaskState.INTERRUPTED
    finally:
        engine.dispose()


@pytest.mark.anyio
async def test_phase1_demo_and_restart_recovery(demo_settings: Settings) -> None:
    async with run_demo_app(demo_settings) as (app, client):
        csrf = await pair(app, client)
        task_id, approval = await submit(client, csrf, "demo-success")
        retry = await client.post(
            TASKS, headers=csrf, json=demo_request("demo-success")
        )
        assert (
            retry.json()["task_id"] == task_id
            and len((await client.get(APPROVALS)).json()) == 1
        )
        mismatch = await client.post(
            TASKS,
            headers=csrf,
            json={**demo_request("demo-success"), "require_approval": False},
        )
        assert mismatch.status_code == 409
        decision_url = f"{APPROVALS}/{approval['id']}/decision"
        wrong = await client.post(
            decision_url,
            headers=csrf,
            json={"decision": "approve", "scope_hash": "0" * 64},
        )
        assert wrong.status_code == 409
        assert (await client.get(f"{TASKS}/{task_id}")).json()[
            "state"
        ] == "WAITING_APPROVAL"
        approved = await client.post(
            decision_url,
            headers=csrf,
            json={"decision": "approve", "scope_hash": approval["scope_hash"]},
        )
        assert approved.status_code == 200
        stream = await asyncio.wait_for(client.get(f"{TASKS}/{task_id}/events"), 5)
        trace = events(stream.text)
        assert [payload["state"] for _, payload in trace if "state" in payload] == [
            "QUEUED",
            "PLANNING",
            "WAITING_APPROVAL",
            "READY",
            "RUNNING",
            "VERIFYING",
            "SUCCEEDED",
        ]
        assert trace[-1][1]["result"]["mock"] is True
        resumed = await asyncio.wait_for(
            client.get(
                f"{TASKS}/{task_id}/events", headers={"Last-Event-ID": trace[2][0]}
            ),
            5,
        )
        assert events(resumed.text) == trace[3:]

        denied_id, denied_approval = await submit(client, csrf, "demo-denied")
        denied = await client.post(
            f"{APPROVALS}/{denied_approval['id']}/decision",
            headers=csrf,
            json={"decision": "deny", "scope_hash": denied_approval["scope_hash"]},
        )
        assert denied.status_code == 200
        denied_stream = await asyncio.wait_for(
            client.get(f"{TASKS}/{denied_id}/events"), 5
        )
        assert [payload["state"] for _, payload in events(denied_stream.text)] == [
            "QUEUED",
            "PLANNING",
            "WAITING_APPROVAL",
            "DENIED",
        ]
        waiting_id, waiting_approval = await submit(client, csrf, "demo-restart")

    async with run_demo_app(demo_settings) as (app, client):
        csrf = await pair(app, client)
        detail = await client.get(f"{TASKS}/{task_id}")
        assert detail.json()["result"] == trace[-1][1]["result"]
        assert (await client.get(APPROVALS)).json() == []
        retry = await client.post(
            TASKS, headers=csrf, json=demo_request("demo-restart")
        )
        assert retry.json()["task_id"] == waiting_id
        recovery = await asyncio.wait_for(client.get(f"{TASKS}/{waiting_id}/events"), 5)
        replay = events(recovery.text)
        assert [payload["state"] for _, payload in replay] == [
            "QUEUED",
            "PLANNING",
            "WAITING_APPROVAL",
            "INTERRUPTED",
        ]
        assert replay[-1][1]["reason"] == "startup_recovery"
        stale = await client.post(
            f"{APPROVALS}/{waiting_approval['id']}/decision",
            headers=csrf,
            json={"decision": "approve", "scope_hash": waiting_approval["scope_hash"]},
        )
        assert stale.status_code == 409
