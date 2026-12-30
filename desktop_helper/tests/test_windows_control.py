import asyncio
import io
import os
import sys
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from queue import Queue
from threading import Event, Thread

import pytest

from desktop_helper import control, uia

pytestmark = pytest.mark.skipif(
    sys.platform != "win32", reason="Native Windows control"
)


@dataclass(frozen=True)
class Fixture:
    host: int
    checkbox: int
    push_button: int


@pytest.fixture
def fixture() -> Iterator[Fixture]:
    import win32api
    import win32con
    import win32gui

    handles: Queue[Fixture] = Queue()
    stop = Event()

    def create() -> None:
        instance = win32api.GetModuleHandle(None)
        host = win32gui.CreateWindow(
            "Static",
            "AURA synthetic control",
            win32con.WS_OVERLAPPEDWINDOW,
            0,
            0,
            250,
            150,
            0,
            0,
            instance,
            None,
        )
        child = win32con.WS_CHILD | win32con.WS_VISIBLE
        checkbox = win32gui.CreateWindow(
            "Button",
            "AURA fixture checkbox",
            child | win32con.BS_AUTOCHECKBOX,
            10,
            10,
            150,
            25,
            host,
            0,
            instance,
            None,
        )
        push = win32gui.CreateWindow(
            "Button",
            "AURA fixture push",
            child | win32con.BS_PUSHBUTTON,
            10,
            45,
            150,
            25,
            host,
            0,
            instance,
            None,
        )
        handles.put(Fixture(host, checkbox, push))
        try:
            while not stop.wait(0.01):
                win32gui.PumpWaitingMessages()
        finally:
            win32gui.DestroyWindow(host)

    thread = Thread(target=create, daemon=True)
    thread.start()
    try:
        yield handles.get(timeout=3)
    finally:
        stop.set()
        thread.join(3)
        assert not thread.is_alive()


def _checked(handle: int) -> bool:
    import win32con
    import win32gui

    return (
        win32gui.SendMessage(handle, win32con.BM_GETCHECK, 0, 0) == win32con.BST_CHECKED
    )


def test_explorer_native_minimize_changes_only_the_synthetic_window(fixture):
    import win32gui

    from desktop_helper import explorer, windows_explorer

    pid, created = windows_explorer._identity(fixture.host)
    target = explorer.Target("minimize_downloads", Path("C:/Downloads"), fixture.host, pid, created)
    intent = []
    assert not win32gui.IsIconic(fixture.host)
    assert windows_explorer.execute(target, lambda: intent.append(True)) == "minimized"
    assert intent == [True] and win32gui.IsIconic(fixture.host)


def test_explorer_open_requires_verified_downloads_after_launch(monkeypatch, tmp_path):
    from desktop_helper import explorer, windows_explorer

    windows = iter((set(), {123}))
    calls = []
    monkeypatch.setattr(windows_explorer, "_folder", lambda: tmp_path)
    monkeypatch.setattr(windows_explorer, "downloads_windows", lambda **kwargs: next(windows))
    monkeypatch.setattr(windows_explorer.subprocess, "Popen", lambda args, **kwargs: calls.append(args))
    target = explorer.Target("open_downloads", tmp_path)
    assert windows_explorer.execute(target, lambda: calls.append("approved")) == "opened"
    assert calls[0] == "approved"
    executable, folder = calls[1]
    assert Path(executable).name == "explorer.exe" and folder == str(tmp_path)


def test_only_an_automatic_checkbox_in_the_approved_window_is_accepted(fixture):
    from desktop_helper.windows_control import WindowsControl

    target = WindowsControl(fixture.host, fixture.checkbox).target
    assert (target.window, target.checkbox) == (fixture.host, fixture.checkbox)
    assert target.process > 0 and target.created
    for window, checkbox in (
        (fixture.host, fixture.push_button),
        (fixture.host, fixture.host),
        (fixture.checkbox, fixture.host),
    ):
        with pytest.raises(control.ControlError):
            WindowsControl(window, checkbox)


def test_window_that_is_not_the_foreground_cannot_be_sampled(fixture):
    from desktop_helper.windows_control import WindowsControl

    native = WindowsControl(fixture.host, fixture.checkbox)
    # A hidden synthetic window is never the foreground window.
    assert native.sample() is None


def test_uia_toggle_runs_once_after_pre_dispatch_audit(fixture, monkeypatch):
    from desktop_helper.windows_control import WindowsControl

    native = WindowsControl(fixture.host, fixture.checkbox)

    class SyntheticFocus(uia.WindowsProvider):
        def focused(self):
            return self.from_handle(fixture.checkbox)

    monkeypatch.setattr(uia, "WindowsProvider", SyntheticFocus)
    calls: list[str] = []
    assert not _checked(fixture.checkbox)
    assert native.execute(calls.append, False) == "confirmed_toggled"
    assert calls == ["uia_toggle"]
    assert _checked(fixture.checkbox)


def test_revoked_ownership_prevents_the_native_toggle(fixture, monkeypatch):
    from desktop_helper.windows_control import WindowsControl

    native = WindowsControl(fixture.host, fixture.checkbox)

    class SyntheticFocus(uia.WindowsProvider):
        def focused(self):
            return self.from_handle(fixture.checkbox)

    monkeypatch.setattr(uia, "WindowsProvider", SyntheticFocus)

    def revoked(mechanism: str) -> None:
        raise control.ControlError("Ownership was revoked.")

    with pytest.raises(control.ControlError):
        native.execute(revoked, False)
    assert not _checked(fixture.checkbox)


def test_unfocused_checkbox_is_not_toggled(fixture):
    from desktop_helper.windows_control import WindowsControl

    native = WindowsControl(fixture.host, fixture.checkbox)
    calls: list[str] = []
    with pytest.raises(control.ControlError):
        native.execute(calls.append, False)
    assert calls == [] and not _checked(fixture.checkbox)


def test_targeted_windows_click_toggles_only_the_named_checkbox(fixture):
    from desktop_helper.windows_control import _BM_CLICK, WindowsControl

    native = WindowsControl(fixture.host, fixture.checkbox)
    assert not _checked(fixture.checkbox)
    native._checkbox_message(_BM_CLICK)
    assert _checked(fixture.checkbox)


def test_unchanged_checkbox_is_not_reported_as_confirmed(fixture, monkeypatch):
    from desktop_helper.windows_control import WindowsControl

    native = WindowsControl(fixture.host, fixture.checkbox)

    class SyntheticFocus(uia.WindowsProvider):
        def focused(self):
            return self.from_handle(fixture.checkbox)

    monkeypatch.setattr(uia, "WindowsProvider", SyntheticFocus)
    monkeypatch.setattr(native, "_checkbox_message", lambda message: 0)
    with pytest.raises(control.ControlError, match="could not be confirmed"):
        native.execute(lambda mechanism: None, False)


@pytest.mark.parametrize("interruption", [None, "stop", "takeover", "expired", "stale"])
def test_scoped_fixture_input_stays_with_the_native_controller(fixture, monkeypatch, interruption):
    from desktop_helper.windows_control import WindowsControl

    native = WindowsControl(fixture.host, fixture.checkbox)

    class SyntheticFocus(uia.WindowsProvider):
        def focused(self):
            return self.from_handle(fixture.checkbox)

    monkeypatch.setattr(uia, "WindowsProvider", SyntheticFocus)
    focus = control.Focus(0, (0, 0, 250, 150))
    now = 1.0
    records = []
    controller = control.Controller(
        native.target,
        allow_click=False,
        sample=lambda: focus,
        action=native.execute,
        audit=records.append,
        launch=lambda run: run(),
        clock=lambda: now,
    )
    assert controller.command("toggle")["accepted"] is False
    assert controller.arm()
    if interruption in ("stop", "takeover"):
        controller.command(interruption)
    elif interruption == "expired":
        now += control.LEASE_SECONDS
    elif interruption == "stale":
        focus = replace(focus, geometry=(10, 0, 260, 150))
    assert controller.command("toggle")["accepted"] is (interruption is None)
    assert _checked(fixture.checkbox) is (interruption is None)
    assert controller.command("toggle")["accepted"] is False
    assert sum(event["event"] == "dispatch" for event in records) == int(interruption is None)


def test_windows_mcp_rejects_stale_or_unrelated_fixture_before_launch(fixture):
    from desktop_helper.windows_control import WindowsControl
    from desktop_helper.windows_mcp import observe_checkbox

    target = WindowsControl(fixture.host, fixture.checkbox).target
    for stale in (
        replace(target, created="stale"),
        replace(target, checkbox=fixture.push_button),
        replace(target, window=fixture.push_button),
    ):
        with pytest.raises(control.ControlError, match="fixture target"):
            asyncio.run(observe_checkbox(Path("missing-python.exe"), stale))


def test_isolated_windows_mcp_observes_only_the_fixture(fixture, monkeypatch, tmp_path):
    import psutil
    from mcp.client import stdio

    from desktop_helper import __main__ as helper
    from desktop_helper.windows_control import WindowsControl
    from desktop_helper.windows_mcp import observe_checkbox

    configured = os.environ.get("AURA_TEST_WINDOWS_MCP_PYTHON")
    if not configured:
        pytest.skip("Set AURA_TEST_WINDOWS_MCP_PYTHON to the pinned Python 3.14 runtime")
    runtime = Path(configured)
    native = WindowsControl(fixture.host, fixture.checkbox)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    children: list[int] = []
    start_process = stdio._create_platform_compatible_process

    async def record_process(*args, **kwargs):
        process = await start_process(*args, **kwargs)
        children.append(process.pid)
        return process

    monkeypatch.setattr(stdio, "_create_platform_compatible_process", record_process)

    class SyntheticFocus(uia.WindowsProvider):
        def focused(self):
            return self.from_handle(fixture.checkbox)

    monkeypatch.setattr(uia, "WindowsProvider", SyntheticFocus)
    before = asyncio.run(observe_checkbox(runtime, native.target))
    assert before.checked is False and not _checked(fixture.checkbox)

    class Terminal(io.StringIO):
        def isatty(self) -> bool:
            return True

    preflight_owners = []
    with monkeypatch.context() as console:
        console.setattr(sys, "stdin", Terminal())
        console.setattr(sys, "stdout", Terminal())
        console.setattr(helper.ipc, "in_interactive_session", lambda: True)
        console.setattr(
            helper, "_serve_control",
            lambda controller, _: preflight_owners.append(controller.command("state")["owner"]),
        )
        assert helper.main([
            "--start", "--approve-toggle", str(fixture.host), str(fixture.checkbox),
            "--windows-mcp-runtime", str(runtime),
        ]) == 0
    assert preflight_owners == ["NONE"] and not _checked(fixture.checkbox)
    controller = control.Controller(
        native.target,
        allow_click=False,
        sample=lambda: control.Focus(0, (0, 0, 250, 150)),
        action=native.execute,
        audit=lambda event: None,
        launch=lambda run: run(),
    )
    assert controller.arm()
    assert controller.command("toggle")["accepted"] is True
    after = asyncio.run(observe_checkbox(runtime, native.target))
    assert after.checked is True and _checked(fixture.checkbox)
    assert controller.command("toggle")["accepted"] is False
    assert len(children) == 3 and not any(psutil.pid_exists(pid) for pid in children)
