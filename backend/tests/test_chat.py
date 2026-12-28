import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents import orchestrator
from app.api.auth import CSRF_HEADER
from app.config import OllamaSettings, Settings
from app.db.engine import DATABASE_FILENAME, create_sqlite_engine
from app.db.models import AuditLog, Conversation, Message, Task, TaskStep
from app.main import create_app
from app.monitoring.gpu_slot import GpuSlot
from app.projects import register_project
from app.security.policy import PolicyDecision
from app.tools import registry
from app.tools.downloads_controls import DownloadControl, DownloadsControls
from app.tools.system_status import SystemStatus
from app.workers.ollama import OllamaClient

URL = "/api/v1/conversations"


@pytest.mark.anyio
@pytest.mark.parametrize("status", ["ok", "not_found", "not_enabled"])
async def test_downloads_chat_returns_fixed_helper_status(
    http, app, monkeypatch, model_calls, status
):
    scope_calls = []

    def read():
        scope_calls.append(True)
        controls = (DownloadControl("button", "Sort"),) if status == "ok" else ()
        return DownloadsControls(status, controls)

    monkeypatch.setattr(registry, "read_downloads_controls", read)
    headers = await pair(http, app)
    identifier = await conversation(http, headers)
    response = await http.post(
        f"{URL}/{identifier}/messages",
        headers=headers,
        json=text_request("ช่วยดูว่าหน้าต่าง Downloads มีปุ่มอะไรบ้าง", "downloads"),
    )
    assert response.status_code == 202
    task_id = response.json()["task_id"]
    await asyncio.wait_for(http.get(f"/api/v1/tasks/{task_id}/events"), timeout=5)
    detail = (await http.get(f"/api/v1/tasks/{task_id}")).json()
    steps = detail["result"]["details"]["steps"]
    assert steps[0]["tool"] == "read_downloads_controls"
    assert steps[0]["output"]["status"] == status
    assert steps[0]["output"]["controls"] == (
        [{"role": "button", "name": "Sort"}] if status == "ok" else []
    )
    assert scope_calls == [True] and not model_calls


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    data = tmp_path / "runtime"
    monkeypatch.setenv("AURA_DATA_DIR", str(data))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "profile"))
    command.upgrade(
        Config(str(Path(__file__).resolve().parents[1] / "alembic.ini")), "head"
    )
    return Settings(data_dir=data)


@pytest.fixture
def model_calls(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    calls: list[dict] = []

    async def fake_model(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        calls.append(payload)
        text = payload["messages"][-1]["content"]
        if text == "model unavailable":
            raise httpx.ConnectError("Offline fixture", request=request)
        return httpx.Response(
            200,
            json={
                "done": True,
                "message": {
                    "role": "assistant",
                    "content": json.dumps(
                        {"reply": f"Reply to {text}"}, ensure_ascii=False
                    ),
                    "thinking": "private fixture reasoning",
                },
            },
        )

    def client(settings: OllamaSettings, slot: GpuSlot) -> OllamaClient:
        return OllamaClient(settings, slot, transport=httpx.MockTransport(fake_model))

    monkeypatch.setattr("app.main.OllamaClient", client)
    monkeypatch.setattr(
        registry, "get_system_status", lambda: SystemStatus(12.5, 2000, 1000, None)
    )
    return calls


@pytest.fixture
async def app(settings: Settings, model_calls: list[dict]) -> AsyncIterator[FastAPI]:
    application = create_app(settings)
    async with application.router.lifespan_context(application):
        yield application


@pytest.fixture
async def http(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://aura.test"
    ) as client:
        yield client


async def pair(client: httpx.AsyncClient, app: FastAPI) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/pair", json={"code": app.state.auth.start_pairing()}
    )
    assert response.status_code == 200
    return {CSRF_HEADER: response.json()["csrf_token"]}


async def conversation(client: httpx.AsyncClient, csrf: dict[str, str]) -> str:
    response = await client.post(URL, headers=csrf, json={"title": "Example"})
    assert response.status_code == 201
    return response.json()["id"]


def text_request(message: str, key: str, **options: object) -> dict[str, object]:
    return {"message": message, "idempotency_key": key, **options}


def test_chat_migration_preserves_existing_conversations_and_messages(
    settings: Settings,
) -> None:
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.downgrade(config, "0002")
    conversation_id, message_id = uuid4(), uuid4()
    engine = create_sqlite_engine(settings.data_dir / DATABASE_FILENAME)
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO conversations (id, title) VALUES (?, ?)",
                (conversation_id.hex, "Existing"),
            )
            connection.exec_driver_sql(
                "INSERT INTO messages (id, conversation_id, role, content) VALUES (?, ?, ?, ?)",
                (message_id.hex, conversation_id.hex, "user", "Existing message"),
            )
        command.upgrade(config, "head")
        with Session(engine) as session:
            saved = session.get_one(Conversation, conversation_id)
            message = session.get_one(Message, message_id)
            assert saved.summary == "" and saved.title == "Existing"
            assert (
                message.content == "Existing message"
                and message.idempotency_key is None
            )
        command.check(config)
    finally:
        engine.dispose()


@pytest.mark.anyio
async def test_chat_routes_inherit_session_and_csrf_gate(
    http: httpx.AsyncClient, app: FastAPI
) -> None:
    missing = f"{URL}/{uuid4()}/messages"
    for method, url in (
        ("GET", URL),
        ("POST", URL),
        ("GET", missing),
        ("POST", missing),
    ):
        assert (await http.request(method, url)).status_code == 401
    headers = await pair(http, app)
    assert (await http.post(URL, json={})).status_code == 403
    identifier = await conversation(http, headers)
    listed = await http.get(URL)
    assert listed.status_code == 200 and listed.json()[0]["id"] == identifier
    assert (await http.get(missing)).status_code == 404
    assert (
        await http.post(missing, headers=headers, json=text_request("hi", "missing"))
    ).status_code == 404
    assert (
        await http.post(f"{URL}/{identifier}/messages", json=text_request("hi", "csrf"))
    ).status_code == 403


@pytest.mark.anyio
async def test_chat_uses_bounded_context_and_keeps_only_visible_messages(
    http: httpx.AsyncClient,
    app: FastAPI,
    model_calls: list[dict],
    settings: Settings,
) -> None:
    headers = await pair(http, app)
    identifier = await conversation(http, headers)
    url = f"{URL}/{identifier}/messages"
    for index in range(5):
        response = await http.post(
            url,
            headers=headers,
            json=text_request(f"message-{index}", f"turn-{index}", worker="claude"),
        )
        assert response.status_code == 200
        assert response.json()["requested_worker"] == "claude"
        assert response.json()["selected_worker"] == "local"
        assert response.json()["reply"] == f"Reply to message-{index}"
    assert len(model_calls) == 5 and all(call["think"] is False for call in model_calls)
    context = model_calls[-1]["messages"]
    assert context[1]["content"].startswith("Earlier conversation excerpts")
    assert "message-0" in context[1]["content"]
    assert {item["content"] for item in context[2:-1] if item["role"] == "user"} == {
        "message-1",
        "message-2",
        "message-3",
    }
    result = (await http.get(url, params={"limit": 2})).json()
    assert [(row["role"], row["content"]) for row in result] == [
        ("user", "message-4"),
        ("assistant", "Reply to message-4"),
    ]
    assert "response_json" not in result[0]
    engine = create_sqlite_engine(settings.data_dir / DATABASE_FILENAME)
    try:
        with Session(engine) as session:
            entries = session.scalars(select(Message)).all()
            assert len(entries) == 10 and {row.role for row in entries} == {
                "user",
                "assistant",
            }
            assert "private fixture reasoning" not in json.dumps(
                [row.content for row in entries]
            )
            assert not session.scalars(select(Task)).all()
    finally:
        engine.dispose()


@pytest.mark.anyio
async def test_duplicate_sync_turn_is_replayed_and_offline_ollama_is_clear(
    http: httpx.AsyncClient,
    app: FastAPI,
    model_calls: list[dict],
    settings: Settings,
) -> None:
    headers = await pair(http, app)
    identifier = await conversation(http, headers)
    url = f"{URL}/{identifier}/messages"
    payload = text_request("Hello", "same")
    one, two = await asyncio.gather(
        *(http.post(url, headers=headers, json=payload) for _ in range(2))
    )
    assert one.status_code == two.status_code == 200 and one.json() == two.json()
    assert len(model_calls) == 1
    restarted = create_app(settings)
    async with (
        restarted.router.lifespan_context(restarted),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=restarted),
            base_url="http://aura.test",
            cookies=http.cookies,
        ) as after_restart,
    ):
        replay = await after_restart.post(url, headers=headers, json=payload)
        assert replay.json() == one.json() and len(model_calls) == 1
    assert (
        await http.post(url, headers=headers, json=text_request("different", "same"))
    ).status_code == 409
    offline = await http.post(
        url, headers=headers, json=text_request("model unavailable", "offline")
    )
    assert offline.status_code == 503
    assert len((await http.get(url)).json()) == 2


@pytest.mark.anyio
@pytest.mark.parametrize(
    "prompt",
    ["system status", "การใช้งานcpu", "หมายถึงดูการใช้งานcpuของเครื่องตัวเองหน่อย"],
)
async def test_action_turn_queues_once_and_streams_actual_local_result(
    http: httpx.AsyncClient,
    app: FastAPI,
    model_calls: list[dict],
    settings: Settings,
    prompt: str,
) -> None:
    headers = await pair(http, app)
    identifier = await conversation(http, headers)
    url = f"{URL}/{identifier}/messages"
    payload = text_request(prompt, "status")
    response = await http.post(url, headers=headers, json=payload)
    assert response.status_code == 202 and response.json()["selected_worker"] == "local"
    task_id = response.json()["task_id"]
    replay = await http.post(url, headers=headers, json=payload)
    assert (
        replay.status_code == 202
        and replay.json() == response.json()
        and not model_calls
    )
    streamed = await asyncio.wait_for(
        http.get(f"/api/v1/tasks/{task_id}/events"), timeout=5
    )
    assert streamed.status_code == 200 and '"state": "SUCCEEDED"' in streamed.text
    detail = (await http.get(f"/api/v1/tasks/{task_id}")).json()
    assert detail["conversation_id"] == identifier and detail["result"]["mock"] is False
    assert detail["result"]["details"]["steps"][0]["output"]["cpu_percent"] == 12.5
    history = (await http.get(url)).json()
    assert [(row["role"], row["task_id"]) for row in history] == [
        ("user", task_id),
        ("assistant", None),
    ]
    assert "response_json" not in history[0]
    engine = create_sqlite_engine(settings.data_dir / DATABASE_FILENAME)
    try:
        with Session(engine) as session:
            step = session.scalars(select(TaskStep)).one()
            assert step.state == "SUCCEEDED"
            allowed = session.scalars(
                select(AuditLog).where(AuditLog.task_id == UUID(task_id))
            ).all()
            assert {(row.action, row.outcome) for row in allowed} == {
                ("chat.plan", "accepted"),
                ("policy.authorize", "allow"),
            }
    finally:
        engine.dispose()


@pytest.mark.anyio
async def test_project_plan_executes_dependencies_and_lists_only_guarded_entries(
    http: httpx.AsyncClient,
    app: FastAPI,
    settings: Settings,
    tmp_path: Path,
) -> None:
    directory = tmp_path / "project"
    directory.mkdir()
    (directory / "README.md").touch()
    (directory / ".env").touch()
    engine = create_sqlite_engine(settings.data_dir / DATABASE_FILENAME)
    try:
        with Session(engine) as session, session.begin():
            project_id = register_project(
                session, name="Fixture", allowed_root=directory
            ).id
    finally:
        engine.dispose()
    headers = await pair(http, app)
    identifier = await conversation(http, headers)
    res = await http.post(
        f"{URL}/{identifier}/messages",
        headers=headers,
        json=text_request(
            "Check system status first, then list the selected project's entries.",
            "project",
            project_id=str(project_id),
            worker="local",
        ),
    )
    assert res.status_code == 202
    task_id = res.json()["task_id"]
    await asyncio.wait_for(http.get(f"/api/v1/tasks/{task_id}/events"), timeout=5)
    detail = (await http.get(f"/api/v1/tasks/{task_id}")).json()
    results = detail["result"]["details"]["steps"]
    assert [result["tool"] for result in results] == [
        "get_system_status",
        "list_project_files",
    ]
    assert results[1]["output"]["entries"] == [{"name": "README.md", "kind": "file"}]


@pytest.mark.anyio
async def test_denied_plan_and_unavailable_cloud_selection_never_enqueue(
    http: httpx.AsyncClient,
    app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    headers = await pair(http, app)
    identifier = await conversation(http, headers)
    url = f"{URL}/{identifier}/messages"
    offline = await http.post(
        url,
        headers=headers,
        json=text_request("system status", "cloud", worker="codex"),
    )
    assert (
        offline.status_code == 200 and offline.json()["status"] == "worker_unavailable"
    )
    assert offline.json()["task_id"] is None
    named_cloud = await http.post(
        url,
        headers=headers,
        json=text_request(
            "Use Codex to collect this computer's status.", "named-cloud"
        ),
    )
    assert named_cloud.json()["status"] == "worker_unavailable"
    assert named_cloud.json()["task_id"] is None
    monkeypatch.setattr(orchestrator, "evaluate", lambda scope: PolicyDecision.DENY)
    denied = await http.post(
        url, headers=headers, json=text_request("system status", "denied")
    )
    assert denied.status_code == 200 and denied.json()["status"] == "denied"
    assert denied.json()["task_id"] is None
    assert (await http.get("/api/v1/tasks")).json() == []
