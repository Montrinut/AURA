import json
import sys
from collections.abc import Iterator
from threading import Event, Thread
from uuid import uuid4

import pytest

from desktop_helper import control, ipc

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows named pipes")


def _serve(operate) -> Iterator[tuple[str, str]]:
    name, sid = ipc._endpoint()
    name = f"{name}.test.{uuid4().hex}"
    ready, stop = Event(), Event()
    errors: list[Exception] = []

    def run() -> None:
        try:
            ipc._serve(name, sid, ready.set, stop.is_set, None, operate)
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


def test_unknown_control_frames_are_ignored(enabled):
    name, sid = enabled
    try:
        reply = ipc._exchange(
            name,
            sid,
            2,
            b'{"version":1,"op":"control_shell","cmd":"calc"}',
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
