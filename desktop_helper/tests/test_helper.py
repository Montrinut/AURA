import io
import json
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from threading import Event, Thread
from time import monotonic, sleep
from uuid import uuid4

import pytest

from desktop_helper import ipc
from desktop_helper.__main__ import main

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows named pipes")
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def endpoint() -> tuple[str, str]:
    name, sid = ipc._endpoint()
    return f"{name}.test.{uuid4().hex}", sid


@pytest.fixture
def listener(endpoint, request) -> Iterator[tuple[str, str]]:
    name, sid = endpoint
    ready, stop = Event(), Event()
    errors = []

    def serve():
        try:
            ipc._serve(
                name, sid, ready.set, stop.is_set, getattr(request, "param", None)
            )
        except ipc.DesktopIpcError as error:
            errors.append(error)
            ready.set()

    thread = Thread(target=serve, daemon=True)
    thread.start()
    try:
        assert ready.wait(3) and not errors, errors
        yield endpoint
    finally:
        stop.set()
        thread.join(3)
        assert not thread.is_alive() and not errors, errors


def test_status_round_trips_over_an_actual_local_pipe(listener):
    assert ipc._query(*listener, 2)
    assert ipc._query(*listener, 2)


def test_uia_requests_are_disabled_in_status_only_mode(listener):
    name, sid = listener
    response = ipc._exchange(
        name, sid, 2, ipc._UIA_REQUESTS["tree"], ipc.uia.MAX_REPLY_BYTES
    )
    assert response is not None
    assert json.loads(response) == {"version": 1, "error": "uia_disabled"}
    assert ipc._query(name, sid, 2)


def _synthetic_uia(view):
    return json.dumps(
        {"version": 1, "view": view, "elements": [{"name": "fixture" * 300}]}
    ).encode()


@pytest.mark.parametrize("listener", [_synthetic_uia], indirect=True)
def test_opt_in_uia_reply_round_trips_without_changing_status_frame_limit(
    listener, monkeypatch
):
    monkeypatch.setattr(ipc, "_endpoint", lambda: listener)
    result = ipc.query_uia("windows")
    assert result["view"] == "windows"
    assert len(result["elements"][0]["name"]) > ipc._MAX_FRAME
    assert ipc.query_status()


def test_pipe_authenticates_the_actual_child_process(endpoint):
    name, sid = endpoint
    script = """
import sys
from threading import Event, Thread
from desktop_helper import ipc
stop = Event()
def wait_for_parent():
    sys.stdin.readline()
    stop.set()
Thread(target=wait_for_parent, daemon=True).start()
ipc._serve(sys.argv[1], ipc._endpoint()[1], lambda: None, stop.is_set)
"""
    with subprocess.Popen(
        [sys.executable, "-c", script, name],
        cwd=ROOT,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        shell=False,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ) as child:
        try:
            deadline = monotonic() + 5
            while not ipc._query(name, sid, 1):
                if child.poll() is not None or monotonic() >= deadline:
                    pytest.fail("The fixture helper stopped before answering.")
                sleep(0.02)
            with pytest.raises(ipc.DesktopIpcError, match="identity did not match"):
                ipc._query(name, "different fixture identity", 2)
        finally:
            try:
                _, diagnostics = child.communicate(input="stop\n", timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.communicate()
                raise
    assert child.returncode == 0, diagnostics
    assert ipc._query(name, sid, 1) is False


def test_security_descriptor_contains_only_the_logon_group(endpoint):
    _, sid = endpoint
    descriptor = ipc._security(sid).SECURITY_DESCRIPTOR
    acl = descriptor.GetSecurityDescriptorDacl()
    assert acl.GetAceCount() == 1
    _, access, principal = acl.GetAce(0)
    assert ipc.win32security.ConvertSidToStringSid(principal) == sid
    assert access == ipc._client_access()
    assert access & ipc.ntsecuritycon.FILE_APPEND_DATA == 0
    assert descriptor.GetSecurityDescriptorOwner() == ipc._user_sid()


def _connect_test_client(name):
    return ipc.win32file.CreateFile(
        name,
        ipc._client_access(),
        0,
        None,
        ipc.win32con.OPEN_EXISTING,
        ipc.win32con.SECURITY_SQOS_PRESENT | ipc.win32file.SECURITY_IDENTIFICATION,
        None,
    )


@pytest.mark.parametrize("frame", [b'{"version":1,"op":"unknown"}', b"x" * 257])
def test_invalid_messages_are_closed_and_do_not_stop_status(listener, frame):
    name, sid = listener
    handle = _connect_test_client(name)
    try:
        ipc.win32pipe.SetNamedPipeHandleState(
            handle,
            ipc.win32pipe.PIPE_READMODE_MESSAGE | ipc.win32pipe.PIPE_NOWAIT,
            None,
            None,
        )
        try:
            ipc._write(handle, frame)
        except ipc._PeerClosed:
            # Windows may refuse an oversized write before it reaches the reader.
            assert len(frame) > ipc._MAX_FRAME
        else:
            with pytest.raises(ipc._PeerClosed):
                ipc._read(handle, monotonic() + 2)
    finally:
        handle.Close()
    assert ipc._query(name, sid, 2)


def test_idle_client_releases_the_single_instance(listener):
    name, sid = listener
    handle = _connect_test_client(name)
    try:
        assert ipc._query(name, sid, 3)
    finally:
        handle.Close()


def test_server_refuses_unverified_clients_and_keeps_serving(listener, monkeypatch):
    name, sid = listener
    with monkeypatch.context() as patch:
        patch.setattr(ipc, "_client_matches_logon", lambda *_args: False)
        with pytest.raises(ipc.DesktopIpcError):
            ipc._query(name, sid, 2)
    assert ipc._query(name, sid, 2)


def test_only_one_server_instance_can_own_an_endpoint(listener):
    name, sid = listener
    with pytest.raises(ipc.pywintypes.error), ipc._listener(name, sid):
        pytest.fail("The same endpoint started twice.")
    assert ipc._query(name, sid, 2)


def test_cli_requires_an_explicit_interactive_start(monkeypatch):
    def unexpected(*_args, **_kwargs):
        pytest.fail("The status pipe must not be created.")

    monkeypatch.setattr(ipc, "serve_status", unexpected)
    monkeypatch.setattr(ipc, "query_uia", unexpected)
    with pytest.raises(SystemExit) as missing:
        main([])
    assert missing.value.code == 2
    with pytest.raises(SystemExit) as requires_start:
        main(["--enable-uia", "--inspect", "tree"])
    assert requires_start.value.code == 2

    monkeypatch.setattr(sys, "stdin", io.StringIO())
    with pytest.raises(SystemExit) as unavailable:
        main(["--start"])
    assert unavailable.value.code == 2


def test_foreground_indicator_reports_start_and_stop(monkeypatch):
    class Terminal(io.StringIO):
        def isatty(self) -> bool:
            return True

    terminal = Terminal()
    monkeypatch.setattr(sys, "stdin", terminal)
    monkeypatch.setattr(sys, "stdout", terminal)
    monkeypatch.setattr(ipc, "in_interactive_session", lambda: True)

    def serve(show, *, enable_uia, enable_chat_downloads):
        assert not enable_uia and not enable_chat_downloads
        assert not terminal.getvalue()
        show()
        assert "Desktop Helper ACTIVE" in terminal.getvalue()
        raise KeyboardInterrupt

    monkeypatch.setattr(ipc, "serve_status", serve)
    assert main(["--start"]) == 0
    assert terminal.getvalue().endswith("AURA Desktop Helper stopped.\n")
