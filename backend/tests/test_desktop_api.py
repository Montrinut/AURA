import json
import subprocess
import sys
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from queue import Queue
from threading import Event, Thread
from time import monotonic, sleep
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api import desktop
from app.api.auth import CSRF_HEADER
from app.config import Settings
from app.main import create_app

STOP = "/api/v1/desktop/stop"
STOPPED = {
    "version": 1,
    "enabled": True,
    "owner": "HUMAN",
    "stopped": True,
    "accepted": True,
    "action_unconfirmed": False,
}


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


def fake_run(
    monkeypatch: pytest.MonkeyPatch, stdout: bytes | Exception
) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        calls.append({"argv": argv, **kwargs})
        if isinstance(stdout, Exception):
            raise stdout
        return subprocess.CompletedProcess(argv, 0, stdout)

    # Replace only this module's reference so background samplers keep the real subprocess.
    monkeypatch.setattr(
        desktop, "subprocess", SimpleNamespace(**{**vars(subprocess), "run": run})
    )
    return calls


@pytest.mark.anyio
async def test_stop_requires_a_paired_session_and_csrf(
    client: AsyncClient, application: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = fake_run(monkeypatch, json.dumps(STOPPED).encode())
    assert (await client.post(STOP)).status_code == 401
    csrf = await pair(client, application)
    assert (await client.post(STOP)).status_code in (401, 403)
    assert calls == []
    response = await client.post(STOP, headers=csrf)
    assert response.status_code == 200
    assert response.json() == {"status": "stopped"}
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.anyio
async def test_stop_runs_only_the_fixed_argument_list(
    client: AsyncClient, application: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = fake_run(monkeypatch, json.dumps(STOPPED).encode())
    csrf = await pair(client, application)
    await client.post(STOP, headers=csrf, json={"command": "toggle"})
    assert len(calls) == 1
    assert calls[0]["argv"][-3:] == ["desktop_helper", "--control", "stop"]
    assert calls[0]["shell"] is False


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("stdout", "status", "expected"),
    [
        (b"null", 200, "inactive"),
        (json.dumps({**STOPPED, "enabled": False}).encode(), 200, "inactive"),
        (json.dumps({**STOPPED, "accepted": False}).encode(), 503, None),
        (json.dumps({**STOPPED, "owner": "AI"}).encode(), 503, None),
        (json.dumps({**STOPPED, "stopped": False}).encode(), 503, None),
        (
            json.dumps({**STOPPED, "action_unconfirmed": True}).encode(),
            200,
            "stopped_unconfirmed",
        ),
        (json.dumps({**STOPPED, "action_unconfirmed": "yes"}).encode(), 503, None),
        (
            json.dumps(
                {
                    key: value
                    for key, value in STOPPED.items()
                    if key != "action_unconfirmed"
                }
            ).encode(),
            200,
            "stopped_unconfirmed",
        ),
        (b"not json", 503, None),
        (b"[]", 503, None),
        (subprocess.TimeoutExpired("x", 4), 503, None),
        (subprocess.CalledProcessError(1, "x"), 503, None),
        (OSError("missing"), 503, None),
    ],
)
async def test_stop_result_mapping_never_reports_unconfirmed_stop(
    client: AsyncClient,
    application: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
    stdout: bytes | Exception,
    status: int,
    expected: str | None,
) -> None:
    fake_run(monkeypatch, stdout)
    csrf = await pair(client, application)
    response = await client.post(STOP, headers=csrf)
    assert response.status_code == status
    if expected:
        assert response.json() == {"status": expected}


@pytest.fixture
def disposable_window() -> Iterator[int]:
    import win32api
    import win32con
    import win32gui

    windows: Queue[int] = Queue()
    close = Event()

    def serve_window() -> None:
        handle = win32gui.CreateWindow(
            "Static", "AURA stop test", win32con.WS_OVERLAPPEDWINDOW,
            0, 0, 250, 150, 0, 0, win32api.GetModuleHandle(None), None,
        )
        try:
            windows.put(handle)
            while not close.wait(0.01):
                win32gui.PumpWaitingMessages()
        finally:
            win32gui.DestroyWindow(handle)

    thread = Thread(target=serve_window, daemon=True)
    thread.start()
    try:
        yield windows.get(timeout=3)
    finally:
        close.set()
        thread.join(3)
        assert not thread.is_alive()


@pytest.mark.skipif(sys.platform != "win32", reason="Native Windows control and named pipe")
@pytest.mark.anyio
@pytest.mark.parametrize("dispatched", [False, True], ids=["before-dispatch", "in-flight"])
async def test_paired_stop_revokes_explorer_over_real_pipe(
    client: AsyncClient,
    application: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    disposable_window: int,
    dispatched: bool,
) -> None:
    import win32gui

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    from desktop_helper import explorer, ipc, windows_explorer
    from desktop_helper.control import ControlError

    csrf = await pair(client, application)
    name, sid = ipc._endpoint()
    operation: explorer.Operation = "minimize_downloads"
    identity = windows_explorer._identity(disposable_window)
    assert identity is not None
    target = explorer.Target(operation, tmp_path, disposable_window, *identity)
    task = uuid4()
    listening, shutdown = Event(), Event()
    action_waiting, release, finished = Event(), Event(), Event()
    dispatches: list[int] = []
    send_message = win32gui.SendMessageTimeout

    def wait_for_stop() -> None:
        action_waiting.set()
        if not release.wait(8):
            raise ControlError("Fixture action timed out.")

    def send_and_wait(window: int, *args: Any) -> Any:
        assert window == disposable_window
        result = send_message(window, *args)
        dispatches.append(window)
        if dispatched:
            wait_for_stop()
        return result

    def execute(candidate: explorer.Target, before: Callable[[], None]) -> str:
        if not dispatched:
            wait_for_stop()
        return windows_explorer.execute(candidate, before)

    monkeypatch.setattr(win32gui, "SendMessageTimeout", send_and_wait)

    def audit(event: dict[str, object]) -> None:
        if event["event"] == "explorer_finished":
            finished.set()

    controller = explorer.ExplorerController(
        resolve=lambda _: target,
        sample=lambda _: (disposable_window,),
        execute=execute,
        audit=audit,
        launch=lambda run: Thread(target=run, daemon=True).start(),
    )

    # The listener reserves the first pipe instance. A running desktop helper
    # makes setup fail before any stop request can reach its pipe.
    listener = Thread(
        target=ipc._serve,
        args=(name, sid, listening.set, shutdown.is_set, None, controller.control),
        kwargs={"explore": controller.request},
        daemon=True,
    )
    listener.start()
    try:
        assert listening.wait(3), "Could not reserve the desktop helper fixture pipe"
        assert ipc.query_explorer("preview", task, operation)["status"] == "preparing"
        deadline = monotonic() + 2
        while ipc.query_explorer("state", task, operation)["status"] == "preparing":
            assert monotonic() < deadline, "Explorer preview did not finish"
            sleep(0.02)
        assert ipc.query_explorer("run", task, operation)["status"] == "running"
        assert action_waiting.wait(2)
        assert bool(win32gui.IsIconic(disposable_window)) is dispatched

        response = await client.post(STOP, headers=csrf)
        assert response.status_code == 200
        expected = "stopped_unconfirmed" if dispatched else "stopped"
        assert response.json() == {"status": expected}
        state = ipc.query_control("state")
        assert state is not None
        assert state["owner"] == "HUMAN"
        assert state["stopped"] is True
        assert state["action_unconfirmed"] is dispatched
        assert ipc.query_explorer("run", task, operation)["status"] == "revoked"
        assert ipc.query_explorer("preview", uuid4(), operation)["status"] == "revoked"
        release.set()
        assert finished.wait(2)
        terminal = "minimized" if dispatched else "revoked"
        assert ipc.query_explorer("state", task, operation)["status"] == terminal
        assert dispatches == ([disposable_window] if dispatched else [])
        assert bool(win32gui.IsIconic(disposable_window)) is dispatched
    finally:
        release.set()
        shutdown.set()
        listener.join(3)
        assert not listener.is_alive()
