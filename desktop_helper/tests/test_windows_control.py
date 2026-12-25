import sys
from collections.abc import Iterator
from dataclasses import dataclass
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
