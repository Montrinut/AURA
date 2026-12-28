import json
import sys
from collections.abc import Iterator
from pathlib import Path
from threading import Event, Thread
from uuid import uuid4

import pytest

from desktop_helper import control, explorer, ipc

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows named pipes")


def _serve(operate, explore=None) -> Iterator[tuple[str, str]]:
    name, sid = ipc._endpoint()
    name = f"{name}.test.{uuid4().hex}"
    ready, stop = Event(), Event()
    errors: list[Exception] = []

    def run() -> None:
        try:
            ipc._serve(name, sid, ready.set, stop.is_set, None, operate, explore=explore)
        except ipc.DesktopIpcError as error:
            errors.append(error)
            ready.set()

    thread = Thread(target=run, daemon=True)
    thread.start()
    try:
        assert ready.wait(3) and not errors, errors
        yield name, sid
    finally:
        stop.set()
        thread.join(3)
        assert not thread.is_alive() and not errors, errors


@pytest.fixture
def disabled() -> Iterator[tuple[str, str]]:
    yield from _serve(None)


@pytest.fixture
def enabled() -> Iterator[tuple[str, str]]:
    seen: list[str] = []

    def operate(command: control.Command) -> dict[str, str | bool]:
        seen.append(command)
        return {
            "owner": "HUMAN",
            "stopped": command == "stop",
            "accepted": True,
            "action_unconfirmed": command == "stop",
        }

    operate.seen = seen  # type: ignore[attr-defined]
    yield from _serve(operate)


def _ask(endpoint: tuple[str, str], command: control.Command) -> dict[str, object]:
    name, sid = endpoint
    reply = ipc._exchange(name, sid, 2, ipc._CONTROL_REQUESTS[command], ipc._MAX_FRAME)
    assert reply is not None
    return json.loads(reply)


def test_control_requests_are_inert_when_the_helper_has_no_controller(disabled):
    for command in control.COMMANDS:
        assert _ask(disabled, command) == {
            "version": 1,
            "enabled": False,
            "owner": "NONE",
            "stopped": False,
            "accepted": False,
            "action_unconfirmed": False,
        }


def test_control_requests_reach_the_controller_as_fixed_commands(enabled):
    assert _ask(enabled, "stop") == {
        "version": 1,
        "enabled": True,
        "owner": "HUMAN",
        "stopped": True,
        "accepted": True,
        "action_unconfirmed": True,
    }
    assert _ask(enabled, "takeover")["owner"] == "HUMAN"


@pytest.mark.parametrize("frame", [
    b'{"version":1,"op":"control_shell","cmd":"calc"}',
    b'{"version":1,"op":"explorer","verb":"run","task":"00000000-0000-0000-0000-000000000000","operation":"open_downloads","path":"other"}',
])
def test_unknown_control_frames_are_ignored(enabled, frame):
    name, sid = enabled
    try:
        reply = ipc._exchange(
            name,
            sid,
            2,
            frame,
            ipc._MAX_FRAME,
        )
    except ipc._PeerClosed:
        reply = None
    assert not reply
    assert ipc._query(name, sid, 2)


def test_query_control_validates_the_response(monkeypatch, enabled):
    monkeypatch.setattr(ipc, "_endpoint", lambda: enabled)
    result = ipc.query_control("state")
    assert result is not None and result["enabled"] is True
    monkeypatch.setattr(ipc, "_exchange", lambda *args: b'{"version":1,"owner":"AI"}')
    with pytest.raises(ipc.DesktopIpcError):
        ipc.query_control("state")


def test_explorer_stop_arrives_while_native_work_is_pending(monkeypatch):
    ready, release, finished = Event(), Event(), Event()
    native_calls = []
    target = explorer.Target("minimize_downloads", Path("C:/Downloads"), 123, 1, "created")

    def execute(target, before):
        ready.set()
        assert release.wait(3)
        before()
        native_calls.append(target)
        return "minimized"

    def audit(event):
        if event["event"] == "explorer_finished":
            finished.set()

    controller = explorer.ExplorerController(
        resolve=lambda operation: target, sample=lambda target: (123, 20),
        execute=execute, audit=audit, launch=lambda run: Thread(target=run, daemon=True).start(),
    )
    task = uuid4()
    for endpoint in _serve(controller.control, controller.request):
        monkeypatch.setattr(ipc, "_endpoint", lambda: endpoint)
        assert ipc.query_explorer("preview", task, target.operation)["status"] == "preparing"
        assert ipc.query_explorer("state", task, target.operation)["window"] == 123
        assert ipc.query_explorer("run", task, target.operation)["status"] == "running"
        assert ready.wait(2)
        try:
            assert _ask(endpoint, "stop")["stopped"] is True
        finally:
            release.set()
        assert finished.wait(2)
        assert ipc.query_explorer("state", task, target.operation)["status"] == "revoked"
        assert not native_calls
