"""Windows implementation for the explicitly approved native checkbox."""

import ctypes
from collections.abc import Callable
from ctypes import wintypes
from typing import Any

from desktop_helper import uia
from desktop_helper.control import ControlError, Focus, Target


class _GuiThreadInfo(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("active", wintypes.HWND),
        ("focus", wintypes.HWND),
        ("capture", wintypes.HWND),
        ("menu", wintypes.HWND),
        ("move_size", wintypes.HWND),
        ("caret", wintypes.HWND),
        ("rect", wintypes.RECT),
    ]


class _KeyboardInput(ctypes.Structure):
    _fields_ = [
        ("key", wintypes.WORD),
        ("scan", wintypes.WORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("extra", ctypes.c_size_t),
    ]


class _MouseInput(ctypes.Structure):
    _fields_ = [
        ("x", wintypes.LONG),
        ("y", wintypes.LONG),
        ("data", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("extra", ctypes.c_size_t),
    ]


class _InputPayload(ctypes.Union):
    _fields_ = [("keyboard", _KeyboardInput), ("mouse", _MouseInput)]


class _Input(ctypes.Structure):
    _fields_ = [("kind", wintypes.DWORD), ("payload", _InputPayload)]


def focused_handles() -> tuple[int, int]:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(_GuiThreadInfo)]
    info = _GuiThreadInfo()
    info.size = ctypes.sizeof(info)
    if (
        not user32.GetGUIThreadInfo(0, ctypes.byref(info))
        or not info.active
        or not info.focus
    ):
        raise ControlError("No focused window and checkbox could be identified.")
    return int(info.active), int(info.focus)


class WindowsControl:
    def __init__(self, window: int, checkbox: int) -> None:
        import pywintypes  # type: ignore[import-untyped]
        import win32api  # type: ignore[import-untyped]
        import win32gui  # type: ignore[import-untyped]
        import win32process  # type: ignore[import-untyped]

        self._win_error = pywintypes.error
        self._api = win32api
        self._gui = win32gui
        self._process = win32process
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._user32.GetGUIThreadInfo.argtypes = [
            wintypes.DWORD,
            ctypes.POINTER(_GuiThreadInfo),
        ]
        self._user32.OpenInputDesktop.argtypes = [
            wintypes.DWORD,
            wintypes.BOOL,
            wintypes.DWORD,
        ]
        self._user32.OpenInputDesktop.restype = wintypes.HANDLE
        self._user32.CloseDesktop.argtypes = [wintypes.HANDLE]
        self._user32.GetUserObjectInformationW.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.LPDWORD,
        ]
        self._user32.SendInput.argtypes = [
            wintypes.UINT,
            ctypes.POINTER(_Input),
            ctypes.c_int,
        ]
        self._user32.SendInput.restype = wintypes.UINT
        try:
            self.target = self._identity(window, checkbox)
        except self._win_error:
            raise ControlError(
                "The approved window or checkbox could not be identified."
            ) from None

    def _identity(self, window: int, checkbox: int) -> Target:
        gui = self._gui
        # Allow only a standard Win32 automatic two-state checkbox.
        if (
            window == checkbox
            or gui.GetAncestor(checkbox, 2) != window
            or gui.GetClassName(checkbox).lower() != "button"
            or gui.GetWindowLong(checkbox, -16) & 0xF != 3
        ):
            raise ControlError(
                "Select an automatic Win32 checkbox in the approved window."
            )
        _, pid = self._process.GetWindowThreadProcessId(window)
        _, child_pid = self._process.GetWindowThreadProcessId(checkbox)
        if pid != child_pid:
            raise ControlError(
                "The checkbox and window must belong to the same process."
            )
        process = self._api.OpenProcess(0x1000, False, pid)
        try:
            created = self._process.GetProcessTimes(process)["CreationTime"].isoformat()
        finally:
            process.Close()
        return Target(window, checkbox, pid, created)

    def _input_desktop_available(self) -> bool:
        desktop = self._user32.OpenInputDesktop(0, False, 0x0001)
        if not desktop:
            return False
        try:
            name = ctypes.create_unicode_buffer(64)
            return bool(
                self._user32.GetUserObjectInformationW(
                    desktop, 2, name, ctypes.sizeof(name), None
                )
                and name.value.casefold() == "default"
            )
        finally:
            self._user32.CloseDesktop(desktop)

    def sample(self) -> Focus | None:
        target = self.target
        gui = self._gui
        try:
            if (
                not self._input_desktop_available()
                or gui.GetForegroundWindow() != target.window
            ):
                return None
            if self._identity(target.window, target.checkbox) != target:
                return None
            info = _GuiThreadInfo()
            info.size = ctypes.sizeof(info)
            if (
                not self._user32.GetGUIThreadInfo(0, ctypes.byref(info))
                or info.focus != target.checkbox
                or info.flags & 0x1E
                or not gui.IsWindowVisible(target.checkbox)
                or not gui.IsWindowEnabled(target.checkbox)
            ):
                return None
            geometry = (
                *gui.GetWindowRect(target.window),
                *gui.GetWindowRect(target.checkbox),
                *(self._api.GetSystemMetrics(metric) for metric in (76, 77, 78, 79)),
            )
            return Focus(self._api.GetLastInputInfo(), geometry)
        except (self._win_error, ControlError):
            return None

    def _space(self) -> str:
        # Never synthesize a shortcut while a modifier or Space is down.
        if any(
            self._api.GetAsyncKeyState(key) & 0x8000
            for key in (0x10, 0x11, 0x12, 0x5B, 0x5C, 0x20)
        ):
            raise ControlError("A key is held down.")
        events = (_Input * 2)(
            _Input(1, _InputPayload(keyboard=_KeyboardInput(0x20, 0, 0, 0, 0))),
            _Input(1, _InputPayload(keyboard=_KeyboardInput(0x20, 0, 2, 0, 0))),
        )
        sent = self._user32.SendInput(2, events, ctypes.sizeof(_Input))
        if sent == 1:
            self._user32.SendInput(1, ctypes.byref(events[1]), ctypes.sizeof(_Input))
        if sent != 2:
            raise ControlError("The approved key pair could not be delivered.")
        return "space_sent"

    def execute(self, before_dispatch: Callable[[str], None], allow_space: bool) -> str:
        from _ctypes import COMError

        import comtypes

        comtypes.CoInitialize()  # type: ignore[no-untyped-call]
        try:
            return self._execute_uia(before_dispatch, allow_space)
        except (COMError, self._win_error, uia.UiaUnavailable):
            raise ControlError("The approved action could not be confirmed.") from None
        finally:
            comtypes.CoUninitialize()  # type: ignore[no-untyped-call]

    def _execute_uia(
        self, before_dispatch: Callable[[str], None], allow_space: bool
    ) -> str:
        provider = uia.WindowsProvider()
        element: Any = provider.from_handle(self.target.checkbox)
        focused = provider.focused()
        if (
            not element
            or focused is None
            or not provider.same(element, focused)
            or provider.role(element) != 50002
            or not uia.confirm_unprotected(provider, element, provider.desktop())
        ):
            raise ControlError(
                "UI Automation could not confirm a safe focused checkbox."
            )
        pattern = element.GetCurrentPattern(10015)
        if pattern:
            toggle = pattern.QueryInterface(provider.library.IUIAutomationTogglePattern)
            before_dispatch("uia_toggle")
            toggle.Toggle()
            return "uia_toggled"
        if not allow_space:
            raise ControlError("The control does not support UIA Toggle.")
        before_dispatch("space")
        return self._space()
