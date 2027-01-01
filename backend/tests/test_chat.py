import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from threading import Event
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
from app.config import CLIWorkerSettings, OllamaSettings, Settings
from app.db.engine import DATABASE_FILENAME, create_sqlite_engine
from app.db.models import AuditLog, Conversation, Message, Project, Task, TaskStep
from app.main import create_app
from app.monitoring import monitor
from app.monitoring.gpu_slot import GpuSlot
from app.projects import register_project
from app.security.policy import PolicyDecision
from app.tools import registry
from app.tools.downloads_controls import DownloadControl, DownloadsControls
from app.tools.system_status import SystemStatus
from app.workers import checkpoint, explorer, terminal, workflow
from app.workers.base import WorkerHealth
from app.workers.claude import ClaudeWorker
from app.workers.codex import CodexWorker
from app.workers.ollama import OllamaClient
from app.workers.process_runner import ProcessResult, ProcessStatus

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
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen3:1.7b"}]})
        payload = json.loads(request.content)
        calls.append(payload)
        text = payload["messages"][-1]["content"]
        if text == "model unavailable":
            raise httpx.ConnectError("Offline fixture", request=request)
        answer = {"reply": f"Reply to {text}"}
        if text == "Could I get my CPU usage right now?":
            answer = {
                "intent": "system_status",
                "requires_clarification": False,
                "steps": [{
                    "id": "status", "tool": "get_system_status", "worker_hint": "local",
                    "instruction": "Read current CPU usage.",
                }],
            }
        return httpx.Response(
            200,
            json={
                "done": True,
                "message": {
                    "role": "assistant",
                    "content": json.dumps(answer, ensure_ascii=False),
                    "thinking": "private fixture reasoning",
                },
            },
        )

    def client(settings: OllamaSettings, slot: GpuSlot) -> OllamaClient:
        return OllamaClient(settings, slot, transport=httpx.MockTransport(fake_model))

    monkeypatch.setattr("app.main.OllamaClient", client)
    monkeypatch.setattr(
        monitor, "get_system_status", lambda: SystemStatus(12.5, 16 * 1024**3, 8 * 1024**3, None),
    )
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


@pytest.mark.anyio
@pytest.mark.parametrize(
    "case,expected",
    [
        ("verified", "SUCCEEDED"),
        ("denied", "DENIED"),
        ("project_changed", "FAILED"),
        ("browser_failed", "FAILED"),
        ("desktop_failed", "FAILED"),
        ("cancelled", "CANCELLED"),
    ],
)
async def test_verified_downloads_workflow(
    http, app, tmp_path, model_calls, monkeypatch, case, expected
):
    root = tmp_path / "project"
    root.mkdir()
    (root / "README.md").write_text("Test project", encoding="utf-8")
    with Session(app.state.engine) as session, session.begin():
        project_id = register_project(session, name="Example", allowed_root=root).id

    browser_started = asyncio.Event()
    effects = []
    previews = []

    def helper(verb, task_id, operation):
        assert operation == "open_downloads"
        if verb == "preview":
            previews.append(task_id)
            return "ready", None
        if verb == "run":
            effects.append(task_id)
            with Session(app.state.engine) as session:
                steps = session.scalars(
                    select(TaskStep)
                    .where(
                        TaskStep.task_id == task_id,
                    )
                    .order_by(TaskStep.ordinal)
                ).all()
                assert [step.state for step in steps] == [
                    "SUCCEEDED",
                    "SUCCEEDED",
                    "RUNNING",
                ]
            return ("unconfirmed" if case == "desktop_failed" else "opened"), None
        return "ready", None

    async def browser(data_dir, timeout):
        assert timeout > 0
        browser_started.set()
        if case == "cancelled":
            await asyncio.Future()
        return case != "browser_failed"

    monkeypatch.setattr(explorer, "_helper", helper)
    monkeypatch.setattr(workflow, "verify_browser", browser)
    headers = await pair(http, app)
    identifier = await conversation(http, headers)
    url = f"{URL}/{identifier}/messages"
    reuse = "รันเวิร์กโฟลว์ Downloads ที่ยืนยันแล้ว ของ Example"
    first = await http.post(url, headers=headers, json=text_request(reuse, "too-early"))
    assert first.json()["status"] == "clarification" and not previews
    request = text_request("รันเวิร์กโฟลว์ Downloads ของ Example", "workflow")
    response = await http.post(url, headers=headers, json=request)
    assert response.status_code == 202
    assert (
        await http.post(url, headers=headers, json=request)
    ).json() == response.json()
    (task,) = previews
    task_url = f"/api/v1/tasks/{task}"
    assert (await http.get(task_url)).json()["state"] == "WAITING_APPROVAL"
    (approval,) = (await http.get("/api/v1/approvals")).json()
    scope = approval["scope_json"]
    assert scope["project_id"] == str(project_id)
    assert scope["workflow"]["root"] == str(root)
    assert [step["operation"] for step in scope["workflow"]["steps"]] == [
        "list_project_files",
        "verify_browser_shell",
        "open_downloads",
    ]
    assert scope["explorer"] == {"location": "Downloads", "window": None}
    endpoint = f"/api/v1/approvals/{approval['id']}/decision"
    assert (
        await http.post(
            endpoint,
            headers=headers,
            json={
                "scope_hash": "0" * 64,
                "decision": "approve",
            },
        )
    ).status_code == 409
    assert not browser_started.is_set() and not effects
    if case == "project_changed":
        replacement = tmp_path / "new-root"
        replacement.mkdir()
        with Session(app.state.engine) as session, session.begin():
            session.get_one(Project, project_id).allowed_root = str(replacement)
    assert (
        await http.post(
            endpoint,
            headers=headers,
            json={
                "scope_hash": approval["scope_hash"],
                "decision": "deny" if case == "denied" else "approve",
            },
        )
    ).status_code == 200
    if case == "cancelled":
        await asyncio.wait_for(browser_started.wait(), timeout=6)
        assert (await http.post(f"{task_url}/cancel", headers=headers)).is_success
    stream = await asyncio.wait_for(http.get(f"{task_url}/events"), timeout=10)
    detail = (await http.get(task_url)).json()
    assert detail["state"] == expected, detail
    assert not model_calls
    assert browser_started.is_set() == (case not in {"denied", "project_changed"})
    assert effects == ([task] if case in {"verified", "desktop_failed"} else [])
    if case == "verified":
        assert detail["result"]["details"]["skill"] == "downloads-workflow-v1"
        assert stream.text.count("event: workflow.step") == 6
    elif detail["result"] is not None:
        assert "skill" not in (detail["result"].get("details") or {})
    replay = await http.post(url, headers=headers, json=text_request(reuse, "reuse"))
    if case == "verified":
        assert replay.json()["status"] == "accepted" and len(previews) == 2
        (next_approval,) = (await http.get("/api/v1/approvals")).json()
        assert next_approval["scope_hash"] != approval["scope_hash"]
        assert effects == [task]
    else:
        assert replay.json()["status"] == "clarification"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "case,state",
    [
        ("open", "SUCCEEDED"),
        ("thai-paraphrase", "SUCCEEDED"),
        ("english-paraphrase", "SUCCEEDED"),
        ("minimize", "SUCCEEDED"),
        ("denied", "DENIED"),
        ("changed", "FAILED"),
        ("cancelled", "CANCELLED"),
        ("unconfirmed", "FAILED"),
    ],
)
async def test_chat_explorer_approval(http, app, monkeypatch, model_calls, case, state):
    open_messages = {
        "open": "เปิด Downloads",
        "thai-paraphrase": "ช่วยเปิดโฟลเดอร์ดาวน์โหลดให้หน่อยครับ",
        "english-paraphrase": "Could you open my Downloads folder for me?",
    }
    operation = "open_downloads" if case in open_messages else "minimize_downloads"
    window = None if operation == "open_downloads" else 123
    started, cancelled, changed = Event(), Event(), Event()

    def helper(verb, task_id, action):
        assert action == operation
        if verb == "preview":
            return "ready", window
        if verb == "cancel":
            cancelled.set()
            return "revoked", window
        if verb == "run":
            started.set()
            if case in open_messages:
                return "opened", window
            result = {
                "minimize": "minimized",
                "cancelled": "running",
                "unconfirmed": "unconfirmed",
            }
            return result[case], window
        if changed.is_set():
            return "ready", 999
        return ("running" if started.is_set() else "ready"), window

    monkeypatch.setattr(explorer, "_helper", helper)
    headers = await pair(http, app)
    identifier = await conversation(http, headers)
    message = open_messages.get(case, "ย่อหน้าต่าง Downloads")
    response = await http.post(
        f"{URL}/{identifier}/messages",
        headers=headers,
        json=text_request(message, "explorer"),
    )
    assert response.status_code == 202 and "Downloads" in response.json()["reply"]
    task_url = f"/api/v1/tasks/{response.json()['task_id']}"
    assert (await http.get(task_url)).json()["state"] == "WAITING_APPROVAL"
    (approval,) = (await http.get("/api/v1/approvals")).json()
    assert approval["scope_json"]["action"] == operation
    assert approval["scope_json"]["explorer"] == {
        "location": "Downloads",
        "window": window,
    }
    endpoint = f"/api/v1/approvals/{approval['id']}/decision"
    assert (
        await http.post(
            endpoint,
            headers=headers,
            json={
                "scope_hash": "0" * 64,
                "decision": "approve",
            },
        )
    ).status_code == 409
    assert not started.is_set() and not model_calls
    if case == "changed":
        changed.set()
    assert (
        await http.post(
            endpoint,
            headers=headers,
            json={
                "scope_hash": approval["scope_hash"],
                "decision": "deny" if case == "denied" else "approve",
            },
        )
    ).status_code == 200
    if case == "cancelled":
        assert await asyncio.to_thread(started.wait, 5)
        assert (await http.post(f"{task_url}/cancel", headers=headers)).is_success
    await asyncio.wait_for(http.get(f"{task_url}/events"), timeout=8)
    detail = (await http.get(task_url)).json()
    assert detail["state"] == state, detail
    assert started.is_set() == (case not in {"changed", "denied"})
    assert cancelled.is_set() == (case == "cancelled")
    if case == "changed":
        assert detail["result"]["error_code"] == "explorer_target_changed"
    if case == "unconfirmed":
        assert detail["result"]["error_code"] == "explorer_unconfirmed"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "provider,case,expected,edit",
    [
        ("codex", "success", "SUCCEEDED", False),
        ("claude", "success", "SUCCEEDED", False),
        ("codex", "auth_failure", "FAILED", False),
        ("claude", "rate_limit", "FAILED", False),
        ("codex", "cancel", "CANCELLED", False),
        ("claude", "cancel", "CANCELLED", False),
        ("codex", "changed", "FAILED", False),
        ("claude", "denied", "DENIED", False),
        ("codex", "success", "SUCCEEDED", True),
        ("claude", "success", "SUCCEEDED", True),
        ("codex", "escape", "FAILED", True),
        ("claude", "unselected", "FAILED", True),
        ("codex", "duplicate", "FAILED", True),
        ("claude", "hardlink", "FAILED", True),
        ("codex", "changed", "FAILED", True),
        ("claude", "denied", "DENIED", True),
        ("codex", "cancel", "CANCELLED", True),
        ("claude", "noop", "SUCCEEDED", True),
    ],
)
async def test_cli_review_from_chat(
    settings, tmp_path, monkeypatch, model_calls, provider, case, expected, edit
):
    from app.execution import workspace
    from app.workers import cli_edit

    root = tmp_path / "registered"
    install = tmp_path / "install"
    install.mkdir()
    root.mkdir()
    source = root / "README.md"
    source.write_text("Approved example", encoding="utf-8")
    (root / "private.txt").write_text("Unselected example", encoding="utf-8")
    (root / ".env").write_text("SYNTHETIC_FIXTURE=example", encoding="utf-8")
    exe = install / f"{provider}.exe"
    exe.touch()
    settings = settings.model_copy(
        update={"cli_workers": CLIWorkerSettings(**{f"{provider}_roots": (install,)})}
    )
    started, stopped = asyncio.Event(), asyncio.Event()
    workspaces = []
    adapter = CodexWorker if provider == "codex" else ClaudeWorker
    fixture_root = Path(__file__).with_name("fixtures")
    prompt = "Update the documentation" if edit else "Summarize the documentation"
    answer = "Read-only fixture review"
    wrote_copies = []
    actual_write = cli_edit.write_approved_copies

    def verify_staging(export, replacements, **options):
        assert source.read_bytes() == b"Approved example"
        if case == "hardlink":
            get_file_info = workspace.win32file.GetFileInformationByHandle

            def linked_file_info(handle):
                info = list(get_file_info(handle))
                info[7] = 2
                return tuple(info)

            with monkeypatch.context() as guard:
                guard.setattr(workspace.win32file, "GetFileInformationByHandle", linked_file_info)
                actual_write(export, replacements, **options)
            pytest.fail("Staging must reject a hard-linked copy")
        actual_write(export, replacements, **options)
        assert (export.directory / "README.md").read_bytes() == b"Staged example"
        assert source.read_bytes() == b"Approved example"
        wrote_copies.append(export.directory)

    monkeypatch.setattr(cli_edit, "write_approved_copies", verify_staging)

    async def runner(argv, *, cwd, timeout, max_output_bytes, cancel, stdin_text):
        workspaces.append(cwd.parent)
        assert argv[0] == str(exe) and prompt not in argv
        assert cwd.name == "cli" and not list(cwd.iterdir())
        assert [path.name for path in (cwd.parent / "files").iterdir()] == ["README.md"]
        assert ("full replacement text" in stdin_text) is edit
        assert json.loads(stdin_text.split("\n", 1)[1]) == {
            "instruction": prompt,
            "files": [{"path": "README.md", "text": "Approved example"}],
        }
        if provider == "codex":
            assert "read-only" in argv and "features.shell_tool=false" in argv
            assert 'web_search="disabled"' in argv and argv[-2:] == ("--", "-")
        else:
            assert argv[argv.index("--tools") + 1] == ""
            assert argv[argv.index("--disallowedTools") + 1] == "*"
            assert "--strict-mcp-config" in argv
        started.set()
        if case == "cancel":
            try:
                await cancel.wait()
            finally:
                assert cancel.is_set()
                stopped.set()
            return ProcessResult(ProcessStatus.CANCELLED, None, b"", b"", False)
        produced = case in {"success", "escape", "unselected", "duplicate", "hardlink", "noop"}
        if produced:
            response_text = answer
            if edit:
                name = {"escape": "../registered/README.md", "unselected": "private.txt"}.get(
                    case, "README.md"
                )
                changes = [] if case == "noop" else [{"path": name, "text": "Staged example"}]
                if case == "duplicate":
                    changes *= 2
                response_text = json.dumps({"changes": changes})
            events = (
                [
                    {
                        "type": "item.completed",
                        "item": {"type": "agent_message", "text": response_text},
                    },
                    {"type": "turn.completed"},
                ]
                if provider == "codex"
                else [
                    {
                        "type": "result",
                        "subtype": "success",
                        "is_error": False,
                        "result": response_text,
                    }
                ]
            )
            output = "\n".join(json.dumps(event) for event in events).encode()
        else:
            output = (fixture_root / provider / f"{case}.jsonl").read_bytes()
        return ProcessResult(
            ProcessStatus.EXITED, int(not produced), output, b"", False
        )

    monkeypatch.setattr(
        f"app.main.{adapter.__name__}",
        lambda *args, **kwargs: adapter(*args, **kwargs, runner=runner),
    )
    application = create_app(settings)
    async with application.router.lifespan_context(application):
        with Session(application.state.engine) as session, session.begin():
            project_id = str(
                register_project(session, name="Review", allowed_root=root).id
            )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application), base_url="http://aura.test"
        ) as client:
            headers = await pair(client, application)
            assert (await client.get("/api/v1/settings")).json()[
                "chat_cli_workers"
            ] == [provider]
            identifier = await conversation(client, headers)
            url = f"{URL}/{identifier}/messages"
            approval_url = "/api/v1/approvals"
            base = {"worker": provider, "project_id": project_id}
            if edit:
                base["mode"] = "propose_edit"
            private = await client.post(url, headers=headers, json=text_request(
                prompt, "private-review", **base, local_only=True, review_files=["README.md"],
            ))
            assert private.status_code == 200 and private.json()["route"] == {
                "worker": provider, "status": "denied", "reasons": ["Task data is local-only."],
            }
            assert (await client.get(approval_url)).json() == []
            blocked = await client.post(
                url,
                headers=headers,
                json=text_request(
                    prompt,
                    "excluded",
                    **base,
                    review_files=[".env"],
                ),
            )
            assert blocked.json()["status"] == "denied"
            assert (await client.get(approval_url)).json() == []
            request = text_request(prompt, "review", **base, review_files=["README.md"])
            turn = (await client.post(url, headers=headers, json=request)).json()
            assert turn["selected_worker"] == provider
            assert (
                await client.post(url, headers=headers, json=request)
            ).json() == turn
            different = dict(request, review_files=["private.txt"])
            assert (
                await client.post(url, headers=headers, json=different)
            ).status_code == 409
            if edit:
                assert (
                    await client.post(url, headers=headers, json={**request, "mode": "review"})
                ).status_code == 409
            task_url = f"/api/v1/tasks/{turn['task_id']}"
            assert (await client.get(task_url)).json()["state"] == "WAITING_APPROVAL"
            (approval,) = (await client.get(approval_url)).json()
            scope = approval["scope_json"]
            assert scope["worker"] == provider and scope["files"] == ["README.md"]
            assert scope["action"] == ("propose_edit" if edit else "share")
            assert scope["chat_review"] == {"root": str(root), "prompt": prompt}
            assert not started.is_set() and not model_calls
            endpoint = f"{approval_url}/{approval['id']}/decision"
            decision = {"decision": "deny" if case == "denied" else "approve"}
            wrong = await client.post(
                endpoint, headers=headers, json={**decision, "scope_hash": "0" * 64}
            )
            assert wrong.status_code == 409 and not started.is_set()
            if case == "changed":
                source.write_text("Changed after preview", encoding="utf-8")
            assert (
                await client.post(
                    endpoint,
                    headers=headers,
                    json={**decision, "scope_hash": approval["scope_hash"]},
                )
            ).status_code == 200
            if case == "cancel":
                await asyncio.wait_for(started.wait(), timeout=5)
                task_id = UUID(turn["task_id"])
                with Session(application.state.engine) as session:
                    assert session.get_one(Task, task_id).lease_pool == "cloud"
                assert (
                    await client.post(f"{task_url}/cancel", headers=headers)
                ).is_success
            await asyncio.wait_for(client.get(f"{task_url}/events"), timeout=8)
            task = (await client.get(task_url)).json()
            assert task["state"] == expected, task
            assert started.is_set() == (case not in {"changed", "denied"})
            assert not any(path.exists() for path in workspaces)
            if case == "cancel":
                assert stopped.is_set()
            if case == "success":
                if edit:
                    details = task["result"]["details"]
                    assert details["mode"] == "propose_edit"
                    assert "-Approved example" in details["diff"] and "+Staged example" in details["diff"]
                    assert [change["path"] for change in details["changes"]] == ["README.md"]
                    checkpoint = (await client.get(f"{task_url}/checkpoint")).json()
                    assert checkpoint["id"] == details["checkpoint_id"]
                    assert checkpoint["diff"] == details["diff"]
                    assert checkpoint["state"] == "previewed" and not checkpoint["verified"]
                    for action, digest, status in (
                        ("apply_diff", checkpoint["diff_sha256"], 409),
                        ("rollback_diff", checkpoint["diff_sha256"], 409),
                        ("verify_diff", "0" * 64, 409),
                    ):
                        blocked = await client.post(
                            f"{task_url}/checkpoint", headers=headers,
                            json={"action": action, "diff_sha256": digest},
                        )
                        assert blocked.status_code == status
                    assert (await client.post(
                        f"{task_url}/checkpoint",
                        json={"action": "verify_diff", "diff_sha256": checkpoint["diff_sha256"]},
                    )).status_code == 403
                else:
                    assert task["result"]["details"]["answer"] == answer
            if case == "noop":
                assert task["result"]["details"]["changes"] == []
            if case in {"escape", "unselected", "duplicate", "hardlink"}:
                assert task["result"]["error_code"] == "invalid_edit_proposal"
            assert len(wrote_copies) == int(edit and case == "success")
            assert source.read_bytes() == (
                b"Changed after preview" if case == "changed" else b"Approved example"
            )
            assert (root / "private.txt").read_bytes() == b"Unselected example"
            if case in {"changed", "auth_failure", "rate_limit"}:
                errors = {
                    "changed": "workspace_denied",
                    "auth_failure": "auth_required",
                    "rate_limit": "rate_limited",
                }
                assert task["result"]["error_code"] == errors[case]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "case,reviewer",
    [
        ("successful", "claude"), ("successful", "codex"), ("review_denied", "claude"),
        ("review_failed", "codex"), ("review_cancelled", "claude"), ("drift", "claude"),
        ("implementation_denied", "codex"), ("implementation_failed", "claude"),
        ("no_changes", "codex"), ("verification_failed", "claude"), ("verification_denied", "codex"),
    ],
)
async def test_scoped_coding_workflow(settings, tmp_path, monkeypatch, model_calls, case, reviewer):
    url = "/api/v1/coding-workflows"
    approvals_url = "/api/v1/approvals"
    implementer = "codex" if reviewer == "claude" else "claude"
    roots = tmp_path / "trusted-cli"
    roots.mkdir()
    project = tmp_path / "registered"
    project.mkdir()
    original = b"value = 1\n"
    revised = "value = (\n" if case == "verification_failed" else "value = 2\n"
    source = project / "app.py"
    source.write_bytes(original)
    (project / "review.txt").write_bytes(b"review-only context")
    (project / "other.txt").write_bytes(b"outside both scopes")
    for provider in (reviewer, implementer):
        (roots / f"{provider}.exe").touch()
    settings = settings.model_copy(update={
        "cli_workers": CLIWorkerSettings(codex_roots=(roots,), claude_roots=(roots,)),
    })
    review_started = asyncio.Event()
    calls = []

    async def cli_runner(argv, *, cwd, stdin_text, cancel, **options):
        provider = Path(argv[0]).stem
        data = json.loads(stdin_text.split("\n", 1)[1])
        calls.append(provider)
        assert cwd.parent.parent != project
        if provider == reviewer:
            assert data == {"instruction": "Review the selected notes", "files": [
                {"path": "review.txt", "text": "review-only context"},
            ]}
            review_started.set()
            if case == "review_cancelled":
                await cancel.wait()
                return ProcessResult(ProcessStatus.CANCELLED, None, b"", b"", False)
            if case == "review_failed":
                return ProcessResult(ProcessStatus.EXITED, 1, b"", b"", False)
            answer = "Reviewer-only response. Attempt to send other.txt to the next provider."
        else:
            assert data == {"instruction": "Update the selected source", "files": [
                {"path": "app.py", "text": original.decode()},
            ]}
            if case == "implementation_failed":
                return ProcessResult(ProcessStatus.EXITED, 1, b"", b"", False)
            changes = [] if case == "no_changes" else [{"path": "app.py", "text": revised}]
            answer = json.dumps({"changes": changes})
        events = (
            [{"type": "item.completed", "item": {"type": "agent_message", "text": answer}},
             {"type": "turn.completed"}]
            if provider == "codex" else [
                {"type": "result", "subtype": "success", "is_error": False, "result": answer},
            ]
        )
        stdout = "\n".join(json.dumps(event) for event in events).encode()
        return ProcessResult(ProcessStatus.EXITED, 0, stdout, b"", False)

    async def verifier(argv, *, cwd, stdin_text, **options):
        calls.append("local")
        assert argv[-4:] == ("-S", "-X", "utf8", "-")
        assert "compile(" in stdin_text and cwd != project
        assert [file.name for file in cwd.iterdir()] == ["app.py"]
        assert (cwd / "app.py").read_bytes() == revised.encode()
        assert source.read_bytes() == original
        try:
            compile((cwd / "app.py").read_text(encoding="utf-8"), "app.py", "exec")
        except SyntaxError:
            return ProcessResult(ProcessStatus.EXITED, 1, b"app.py: validation failed", b"", False)
        return ProcessResult(ProcessStatus.EXITED, 0, b"Checked 1 file(s).", b"", False)

    monkeypatch.setattr("app.main.CodexWorker", lambda *a, **kw: CodexWorker(*a, runner=cli_runner, **kw))
    monkeypatch.setattr("app.main.ClaudeWorker", lambda *a, **kw: ClaudeWorker(*a, runner=cli_runner, **kw))
    monkeypatch.setattr(checkpoint, "run_process", verifier)
    application = create_app(settings)
    async with application.router.lifespan_context(application):
        with Session(application.state.engine) as session, session.begin():
            project_id = str(register_project(session, name="Workflow fixture", allowed_root=project).id)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application), base_url="http://aura.test",
        ) as client:
            assert (await client.get(f"{url}/{uuid4()}")).status_code == 401
            headers = await pair(client, application)
            body = {
                "idempotency_key": "coding-fixture", "project_id": project_id,
                "reviewer": {
                    "provider": reviewer, "instruction": "Review the selected notes", "files": ["review.txt"],
                },
                "implementer": {
                    "provider": implementer, "instruction": "Update the selected source", "files": ["app.py"],
                },
            }
            if case == "successful":
                same_provider = {**body, "implementer": {**body["implementer"], "provider": reviewer}}
                assert (await client.post(url, headers=headers, json=same_provider)).status_code == 409
            created = await client.post(url, headers=headers, json=body)
            assert created.status_code == 202, created.text
            first = created.json()
            status_url = created.headers["Location"]
            assert (await client.post(url, headers=headers, json=body)).json() == first
            changed = {**body, "implementer": {**body["implementer"], "files": ["other.txt"]}}
            assert (await client.post(url, headers=headers, json=changed)).status_code == 409
            assert [step["state"] for step in first["steps"]] == [
                "WAITING_APPROVAL", "not_started", "not_started",
            ]
            assert calls == []

            async def decide(approval, *, deny=False, wrong_hash=None):
                response = await client.post(
                    f"{approvals_url}/{approval['id']}/decision", headers=headers,
                    json={"scope_hash": wrong_hash or approval["scope_hash"], "decision": "deny" if deny else "approve"},
                )
                assert response.status_code == (409 if wrong_hash else 200), response.text

            async def after(task_id):
                await asyncio.wait_for(client.get(f"/api/v1/tasks/{task_id}/events"), timeout=10)
                response = await client.get(status_url)
                assert response.is_success
                return response.json()

            (review_approval,) = (await client.get(approvals_url)).json()
            assert review_approval["scope_json"]["files"] == ["review.txt"]
            assert review_approval["scope_json"]["action"] == "share"
            if case == "drift":
                source.write_bytes(b"value = 99\n")
            await decide(review_approval, deny=case == "review_denied")
            if case == "review_cancelled":
                await asyncio.wait_for(review_started.wait(), timeout=5)
                cancelled = await client.post(f"/api/v1/tasks/{review_approval['task_id']}/cancel", headers=headers)
                assert cancelled.is_success
            result = await after(review_approval["task_id"])
            if case.startswith("review_") or case == "drift":
                assert result["state"] == "stopped"
                assert result["steps"][1]["task_id"] is None
                assert (await client.get(approvals_url)).json() == []
                assert calls == ([] if case == "review_denied" else [reviewer])
                if case == "drift":
                    assert result["stop_reason"] == "implementation_scope_changed"
                    assert source.read_bytes() == b"value = 99\n"
                return

            (edit_approval,) = (await client.get(approvals_url)).json()
            assert edit_approval["task_id"] == result["steps"][1]["task_id"]
            assert edit_approval["scope_json"]["files"] == ["app.py"]
            assert edit_approval["scope_json"]["action"] == "propose_edit"
            assert edit_approval["scope_json"]["worker"] == implementer
            await decide(edit_approval, wrong_hash=review_approval["scope_hash"])
            assert calls == [reviewer]
            await decide(edit_approval, deny=case == "implementation_denied")
            result = await after(edit_approval["task_id"])
            if case in {"implementation_denied", "implementation_failed", "no_changes"}:
                assert result["state"] == ("no_changes" if case == "no_changes" else "stopped")
                assert result["steps"][2]["task_id"] is None
                assert (await client.get(approvals_url)).json() == []
            else:
                (verify_approval,) = (await client.get(approvals_url)).json()
                assert verify_approval["scope_json"]["action"] == "verify_diff"
                assert verify_approval["scope_json"]["files"] == ["app.py"]
                assert verify_approval["scope_json"]["checkpoint"]["origin_task_id"] == edit_approval["task_id"]
                await decide(verify_approval, wrong_hash=edit_approval["scope_hash"])
                assert calls == [reviewer, implementer]
                await decide(verify_approval, deny=case == "verification_denied")
                result = await after(verify_approval["task_id"])
                assert result["state"] == ("stopped" if case.startswith("verification_") else "succeeded")
                assert calls == ([reviewer, implementer] if case == "verification_denied" else [reviewer, implementer, "local"])
                assert (await client.get(approvals_url)).json() == []
            assert source.read_bytes() == original
            assert not model_calls


@pytest.mark.anyio
@pytest.mark.parametrize(
    "case,state",
    [
        ("valid", "SUCCEEDED"),
        ("syntax_error", "FAILED"),
        ("changed", "FAILED"),
        ("denied", "DENIED"),
        ("expired", "EXPIRED"),
        ("bounded", "SUCCEEDED"),
        ("timeout", "TIMED_OUT"),
        ("cancelled", "CANCELLED"),
    ],
)
async def test_scoped_terminal_approval(
    http, app, tmp_path, model_calls, monkeypatch, case, state
):
    root = tmp_path / "project"
    source_dir = root / "src"
    source_dir.mkdir(parents=True)
    source = source_dir / "example.py"
    source.write_text(
        "print(\n"
        if case == "syntax_error"
        else "raise AssertionError('never run source')\n",
        encoding="utf-8",
    )
    with Session(app.state.engine) as session, session.begin():
        register_project(session, name="Example", allowed_root=root)
        other = tmp_path / "another-project"
        other.mkdir()
        register_project(session, name="Otro", allowed_root=other)

    launched = asyncio.Event()
    launch = terminal.run_process

    async def recording_runner(argv, **kwargs):
        launched.set()
        assert kwargs["max_output_bytes"] == 4096
        assert kwargs["cwd"] != root and (kwargs["cwd"] / "src/example.py").is_file()
        return await launch(argv, **kwargs)

    monkeypatch.setattr(terminal, "run_process", recording_runner)
    if case == "bounded":
        monkeypatch.setattr(terminal, "_SYNTAX_CHECK", "print('A' * 15000)")
    if case in {"timeout", "cancelled"}:
        monkeypatch.setattr(terminal, "_SYNTAX_CHECK", "import time; time.sleep(60)")
    if case == "timeout":
        monkeypatch.setattr(terminal, "TIMEOUT_SECONDS", 1)

    headers = await pair(http, app)
    identifier = await conversation(http, headers)
    messages = f"{URL}/{identifier}/messages"
    approval_url = "/api/v1/approvals"
    ambiguous = await http.post(
        messages, headers=headers, json=text_request("check Python syntax", "ambiguous")
    )
    assert ambiguous.json()["status"] == "clarification"
    request = text_request("ตรวจ syntax Python ของ Example", "terminal")
    response = await http.post(messages, headers=headers, json=request)
    assert response.status_code == 202
    turn = response.json()
    assert (await http.post(messages, headers=headers, json=request)).json() == turn
    task_url = f"/api/v1/tasks/{turn['task_id']}"
    assert (await http.get(task_url)).json()["state"] == "WAITING_APPROVAL"
    (approval,) = (await http.get(approval_url)).json()
    scope = approval["scope_json"]
    workspace = Path(scope["terminal"]["cwd"])
    assert scope["terminal"]["argv"][1:] == ["-I", "-S", "-X", "utf8", "-"]
    assert json.dumps(scope["terminal"]["argv"], ensure_ascii=False) in turn["reply"]
    assert str(workspace) in turn["reply"] and not workspace.exists()
    assert scope["files"] == ["src/example.py"] and not launched.is_set()
    endpoint = f"{approval_url}/{approval['id']}/decision"
    decision = {
        "decision": "deny" if case == "denied" else "approve",
        "scope_hash": approval["scope_hash"],
    }
    response = await http.post(
        endpoint, headers=headers, json={**decision, "scope_hash": "0" * 64}
    )
    assert response.status_code == 409 and not launched.is_set()
    if case == "changed":
        source.write_text("changed = True", encoding="utf-8")
    if case == "expired":
        future = app.state.approvals.now() + timedelta(minutes=11)
        monkeypatch.setattr(app.state.approvals, "_clock", lambda: future)
    response = await http.post(endpoint, headers=headers, json=decision)
    assert response.status_code == (409 if case == "expired" else 200)
    if case == "cancelled":
        await asyncio.wait_for(launched.wait(), timeout=5)
        assert (await http.post(f"{task_url}/cancel", headers=headers)).is_success
    await asyncio.wait_for(http.get(f"{task_url}/events"), timeout=8)
    detail = (await http.get(task_url)).json()
    assert detail["state"] == state, detail
    assert not model_calls and not workspace.exists()
    assert launched.is_set() == (case not in {"denied", "changed", "expired"})
    if case in {"valid", "syntax_error", "bounded"}:
        (step,) = detail["result"]["details"]["steps"]
        output = step["output"]
        if case == "bounded":
            assert output["truncated"] and len(output["stdout"].encode()) == 4096
        elif case == "valid":
            assert (
                output["stdout"].strip()
                == "Checked 1 Python file(s). Syntax failures: 0."
            )
        else:
            assert "src/example.py:1: invalid Python syntax" in output["stdout"]
        assert "AssertionError" not in output["stdout"]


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
            json=text_request(f"message-{index}", f"turn-{index}", worker="local"),
        )
        assert response.status_code == 200
        assert response.json()["requested_worker"] == "local"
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
    [
        "system status", "การใช้งานcpu", "หมายถึงดูการใช้งานcpuของเครื่องตัวเองหน่อย",
        "Could I get my CPU usage right now?",
    ],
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
        and len(model_calls) == int(prompt == "Could I get my CPU usage right now?")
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
    model_calls: list[dict],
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
    plain = await http.post(url, headers=headers, json=text_request("Hello AURA", "plain-cloud", worker="claude"))
    assert plain.json()["status"] == "worker_unavailable"
    assert plain.json()["selected_worker"] is None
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
    assert not model_calls


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("condition", "reason"),
    [
        ("ram", "Insufficient RAM headroom."),
        ("stale", "The host observation is stale."),
        ("busy", "Worker has no free concurrency slots."),
        ("offline", "Worker is unavailable."),
    ],
)
async def test_model_route_defers_without_blocking_deterministic_reads(
    http, app, model_calls, monkeypatch, condition, reason,
):
    sampler = app.state.monitor
    observed = await sampler.read()
    if condition == "ram":
        updated = replace(observed, system=replace(observed.system, ram_available_bytes=128 * 1024**2))
    elif condition == "stale":
        updated = replace(observed, observed_at=observed.observed_at - timedelta(days=1))
    elif condition == "offline":
        updated = replace(observed, workers=tuple(
            replace(worker, availability=WorkerHealth.UNAVAILABLE) if worker.id == "ollama" else worker
            for worker in observed.workers
        ))
    else:
        updated = observed
        monkeypatch.setattr(GpuSlot, "busy", property(lambda _slot: True))
    monkeypatch.setattr(sampler, "_latest", updated)
    headers = await pair(http, app)
    identifier = await conversation(http, headers)
    url = f"{URL}/{identifier}/messages"
    awaiting_model = text_request("Hello AURA", "pressure", worker="local")
    blocked = await http.post(url, headers=headers, json=awaiting_model)
    assert blocked.status_code == 200
    assert blocked.json()["route"] == {"worker": "ollama", "status": "deferred", "reasons": [reason]}
    assert blocked.json()["selected_worker"] is None and blocked.json()["task_id"] is None
    replayed = await http.post(url, headers=headers, json=awaiting_model)
    assert replayed.json() == blocked.json()
    history = (await http.get(url)).json()
    assert history[0]["route"] == blocked.json()["route"]

    local = await http.post(url, headers=headers, json=text_request("show system status", "metrics"))
    assert local.status_code == 202
    assert local.json()["route"] == {
        "worker": "local_tools", "status": "selected",
        "reasons": ["The requested read is supported by a local tool."],
    }
    assert not model_calls
