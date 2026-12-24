import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from starlette.types import Message, Scope

from app.api.auth import COOKIE_NAME, CSRF_HEADER
from app.api.tasks import TASK_BODY_LIMIT
from app.config import Settings
from app.execution.queue import TaskQueue, WorkerPool
from app.execution.state_machine import TransitionEvent
from app.main import create_app

TASKS = "/api/v1/tasks"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def application(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[FastAPI]:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("AURA_DATA_DIR", str(data_dir))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "profile"))
    command.upgrade(
        Config(str(Path(__file__).resolve().parents[1] / "alembic.ini")), "head"
    )
    app = create_app(Settings(data_dir=data_dir))
    async with app.router.lifespan_context(app):
        yield app


@pytest.fixture
async def client(application: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(
        transport=ASGITransport(app=application), base_url="https://aura.test"
    ) as http:
        yield http


async def pair(client: AsyncClient, application: FastAPI) -> dict[str, str]:
    code = application.state.auth.start_pairing()
    response = await client.post("/api/v1/auth/pair", json={"code": code})
    assert response.status_code == 200
    return {CSRF_HEADER: response.json()["csrf_token"]}


def parse_events(body: str) -> list[tuple[int, str, dict[str, object]]]:
    events = []
    for frame in body.strip().split("\n\n"):
        if not frame or frame.startswith(":"):
            continue
        event_id, event_type, data = frame.split("\n")
        events.append((int(event_id[4:]), event_type[7:], json.loads(data[6:])))
    return events


@pytest.mark.anyio
async def test_task_creation_accepts_exact_limit_and_escaped_unicode(
    client: AsyncClient, application: FastAPI
) -> None:
    csrf = await pair(client, application)
    message = "🙂" * 8000
    body = json.dumps(
        {"message": message, "idempotency_key": "byte-limit-boundary"},
        ensure_ascii=True,
    ).encode("ascii")
    body = body.ljust(TASK_BODY_LIMIT, b" ")
    assert len(body) == TASK_BODY_LIMIT
    response = await client.post(
        TASKS, content=body, headers={**csrf, "Content-Type": "application/json"}
    )
    assert response.status_code == 202
    task = await client.get(f"{TASKS}/{response.json()['task_id']}")
    assert task.json()["goal"] == message


@pytest.mark.anyio
async def test_oversized_content_length_is_rejected_without_reading_body(
    client: AsyncClient, application: FastAPI
) -> None:
    csrf = await pair(client, application)
    reads = 0

    async def chunks() -> AsyncIterator[bytes]:
        nonlocal reads
        reads += 1
        yield b"not valid JSON"

    response = await client.post(
        TASKS,
        content=chunks(),
        headers={
            **csrf,
            "Content-Type": "application/json",
            "Content-Length": str(TASK_BODY_LIMIT + 1),
        },
    )
    assert response.status_code == 413 and reads == 0


@pytest.mark.anyio
@pytest.mark.parametrize("declared_length", [None, "1"])
async def test_oversized_stream_is_stopped_before_json_decoding(
    client: AsyncClient, application: FastAPI, declared_length: str | None
) -> None:
    headers = {**await pair(client, application), "Content-Type": "application/json"}
    if declared_length is not None:
        headers["Content-Length"] = declared_length

    # ASGITransport lets us exercise receive events even with an inaccurate header.
    async def chunks() -> AsyncIterator[bytes]:
        yield b"!" * (TASK_BODY_LIMIT // 2)
        yield b"!" * (TASK_BODY_LIMIT // 2 + 1)
        pytest.fail("The route requested another chunk after crossing the byte limit.")

    response = await client.post(TASKS, content=chunks(), headers=headers)
    assert response.status_code == 413
    assert (await client.get(TASKS)).json() == []


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("method", "suffix"),
    [
        ("POST", ""),
        ("GET", ""),
        ("GET", "/{id}"),
        ("POST", "/{id}/cancel"),
        ("GET", "/{id}/events"),
    ],
)
async def test_all_task_routes_require_authentication(
    client: AsyncClient, method: str, suffix: str
) -> None:
    response = await client.request(method, TASKS + suffix.format(id=uuid4()))
    assert response.status_code == 401


@pytest.mark.anyio
async def test_create_idempotent_mock_then_list_read_and_stream(
    client: AsyncClient, application: FastAPI
) -> None:
    csrf = await pair(client, application)
    body = {"message": "ตรวจสถานะ", "worker": "auto", "idempotency_key": "mobile-retry"}
    first, second = await asyncio.gather(
        *(client.post(TASKS, json=body, headers=csrf) for _ in range(2))
    )
    assert first.status_code == second.status_code == 202
    assert first.json() == second.json()
    task_id = first.json()["task_id"]

    streamed = await asyncio.wait_for(
        client.get(f"{TASKS}/{task_id}/events"), timeout=5
    )
    assert streamed.status_code == 200
    assert streamed.headers["content-type"].startswith("text/event-stream")
    assert streamed.headers["cache-control"] == "no-store"
    events = parse_events(streamed.text)
    assert [event[1] for event in events].count("task.created") == 1
    assert [event[2]["percent"] for event in events if event[1] == "task.progress"] == [
        25,
        50,
        75,
        100,
    ]

    detail = await client.get(f"{TASKS}/{task_id}")
    assert detail.status_code == 200
    assert detail.json()["state"] == "SUCCEEDED"
    assert detail.json()["result"]["mock"] is True
    assert detail.json()["result"] == events[-1][2]["result"]
    assert "idempotency_key" not in detail.json() and "lease_id" not in detail.json()
    listing = await client.get(TASKS, params={"limit": 1})
    assert [item["id"] for item in listing.json()] == [task_id]
    assert listing.json()[0]["goal"] == "ตรวจสถานะ"
    assert listing.json()[0]["requested_worker"] == "mock"
    assert (await client.get(TASKS, params={"offset": 1})).json() == []
    assert (
        await client.post(f"{TASKS}/{task_id}/cancel", headers=csrf)
    ).status_code == 409


@pytest.mark.anyio
async def test_cancel_is_idempotent_and_mutations_require_csrf(
    client: AsyncClient, application: FastAPI
) -> None:
    csrf = await pair(client, application)
    queue: TaskQueue = application.state.queue
    task = queue.enqueue(goal="Waiting", idempotency_key="waiting")
    assert (await client.post(TASKS, json={})).status_code == 403
    cancel_url = f"{TASKS}/{task.id}/cancel"
    assert (await client.post(cancel_url)).status_code == 403
    for _ in range(2):
        response = await client.post(cancel_url, headers=csrf)
        assert response.status_code == 202
        assert response.json() == {"task_id": str(task.id), "state": "CANCELLED"}
    stream = await client.get(f"{TASKS}/{task.id}/events")
    assert [event[2]["state"] for event in parse_events(stream.text)] == [
        "QUEUED",
        "CANCEL_REQUESTED",
        "CANCELLED",
    ]


@pytest.mark.anyio
async def test_invalid_inputs_and_missing_records(
    client: AsyncClient, application: FastAPI
) -> None:
    csrf = await pair(client, application)
    valid = {"message": "Check", "idempotency_key": "valid"}
    for invalid in ({"message": "  "}, {"idempotency_key": "  "}, {"worker": "codex"}):
        response = await client.post(TASKS, json={**valid, **invalid}, headers=csrf)
        assert response.status_code == 422
    response = await client.post(
        TASKS, json={**valid, "project_id": str(uuid4())}, headers=csrf
    )
    assert response.status_code == 404
    missing_url = f"{TASKS}/{uuid4()}"
    assert (await client.get(missing_url)).status_code == 404
    assert (await client.post(f"{missing_url}/cancel", headers=csrf)).status_code == 404
    assert (await client.get(f"{missing_url}/events")).status_code == 404
    for invalid_cursor in ("-1", "invalid", str(2**63)):
        response = await client.get(
            f"{missing_url}/events", headers={"Last-Event-ID": invalid_cursor}
        )
        assert response.status_code == 422


@pytest.mark.anyio
async def test_sse_resume_replays_only_later_events_across_batches(
    client: AsyncClient, application: FastAPI
) -> None:
    await pair(client, application)
    queue: TaskQueue = application.state.queue
    task = queue.enqueue(
        goal="Replay", idempotency_key="replay", requested_worker="fixture"
    )
    queue.advance(task.id, TransitionEvent.START_PLANNING)
    queue.advance(task.id, TransitionEvent.PLAN_READY)
    claimed = queue.claim(task.id, WorkerPool.LOCAL)
    assert claimed is not None and claimed.lease_id is not None
    other = queue.enqueue(goal="Other", idempotency_key="other")
    queue.request_cancel(other.id)
    for _ in range(110):
        queue.record_progress(task.id, claimed.lease_id, 50, mock=True)
    queue.request_cancel(task.id)
    queue.finish(
        task.id,
        claimed.lease_id,
        TransitionEvent.CONFIRM_CANCEL,
        result={},
        cancelled_result={},
    )

    url = f"{TASKS}/{task.id}/events"
    initial = await asyncio.wait_for(client.get(url), timeout=5)
    found = parse_events(initial.text)
    stored, terminal = queue.event_batch(task.id, after_id=0, limit=1000)
    assert terminal and len(found) == len(stored) > 100
    assert [event[0] for event in found] == [event.id for event in stored]
    assert {event[2]["task_id"] for event in found} == {str(task.id)}
    resumed = await asyncio.wait_for(
        client.get(url, headers={"Last-Event-ID": str(found[2][0])}), timeout=5
    )
    assert parse_events(resumed.text) == found[3:]
    ended = await client.get(url, headers={"Last-Event-ID": str(found[-1][0])})
    assert ended.status_code == 204 and not ended.content


@pytest.mark.anyio
@pytest.mark.parametrize("revoke", [False, True])
async def test_open_stream_observes_new_events_or_session_revocation(
    client: AsyncClient, application: FastAPI, revoke: bool
) -> None:
    csrf = await pair(client, application)
    queue: TaskQueue = application.state.queue
    task = queue.enqueue(goal="Pending", idempotency_key="stream-live")
    task_id = task.id
    token = client.cookies[COOKIE_NAME]
    scope: Scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "https",
        "path": f"{TASKS}/{task_id}/events",
        "query_string": b"",
        "root_path": "",
        "headers": [
            (b"host", b"aura.test"),
            (b"cookie", f"{COOKIE_NAME}={token}".encode()),
        ],
    }
    frames: list[bytes] = []
    request_received = False

    async def receive() -> Message:
        nonlocal request_received
        if not request_received:
            request_received = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await asyncio.Future()
        raise AssertionError("The connection should stay open until the app ends it.")

    async def send(message: Message) -> None:
        if message["type"] == "http.response.start":
            assert message["status"] == 200
        if message["type"] == "http.response.body" and message.get("body"):
            frames.append(message["body"])
            if len(frames) == 1:
                if revoke:
                    response = await client.post("/api/v1/auth/logout", headers=csrf)
                    assert response.status_code == 204
                await asyncio.to_thread(queue.request_cancel, task_id)

    await asyncio.wait_for(application(scope, receive, send), timeout=5)
    found = parse_events(b"".join(frames).decode())
    expected = ["QUEUED"] if revoke else ["QUEUED", "CANCEL_REQUESTED", "CANCELLED"]
    assert [event[2]["state"] for event in found] == expected
