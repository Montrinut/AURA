"""Windows implementation for the explicitly approved native checkbox."""

import ctypes
from collections.abc import Callable
from ctypes import wintypes
from typing import Any

from desktop_helper import uia
from desktop_helper.control import ControlError, Focus, Target

_BM_GETCHECK = 0x00F0
_BM_CLICK = 0x00F5
_MESSAGE_TIMEOUT_MS = 500
_MESSAGE_FLAGS = 0x0001 | 0x0002 | 0x0020  # BLOCK, ABORTIFHUNG, ERRORONEXIT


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
        self._user32.SendMessageTimeoutW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
            wintypes.UINT,
            wintypes.UINT,
            ctypes.POINTER(ctypes.c_size_t),
        ]
        self._user32.SendMessageTimeoutW.restype = wintypes.LPARAM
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

    def _checkbox_message(self, message: int) -> int:
        target = self.target
        if self._identity(target.window, target.checkbox) != target:
            raise ControlError("The approved checkbox identity changed.")
        value = ctypes.c_size_t()
        if not self._user32.SendMessageTimeoutW(
            target.checkbox,
            message,
            0,
            0,
            _MESSAGE_FLAGS,
            _MESSAGE_TIMEOUT_MS,
            ctypes.byref(value),
        ):
            raise ControlError("The approved checkbox did not answer in time.")
        return value.value

    def execute(self, before_dispatch: Callable[[str], None], allow_click: bool) -> str:
        from _ctypes import COMError

        import comtypes

        comtypes.CoInitialize()  # type: ignore[no-untyped-call]
        try:
            return self._execute_uia(before_dispatch, allow_click)
        except (COMError, self._win_error, uia.UiaUnavailable):
            raise ControlError("The approved action could not be confirmed.") from None
        finally:
            comtypes.CoUninitialize()  # type: ignore[no-untyped-call]

    def _execute_uia(
        self, before_dispatch: Callable[[str], None], allow_click: bool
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
        if not pattern and not allow_click:
            raise ControlError("The control does not support UIA Toggle.")
        previous = self._checkbox_message(_BM_GETCHECK)
        if previous not in (0, 1):
            raise ControlError("The checkbox does not report a two-state value.")
        if pattern:
            toggle = pattern.QueryInterface(provider.library.IUIAutomationTogglePattern)
            before_dispatch("uia_toggle")
            toggle.Toggle()
        else:
            before_dispatch("checkbox_click")
            self._checkbox_message(_BM_CLICK)
        if self._checkbox_message(_BM_GETCHECK) != 1 - previous:
            raise ControlError("The approved checkbox change could not be confirmed.")
        return "confirmed_toggled"
