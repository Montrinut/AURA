"""Resolve and verify fixed Explorer actions in the interactive Windows logon."""

import ctypes
import os
import stat
import subprocess
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path
from time import monotonic, sleep

import pythoncom  # type: ignore[import-untyped]
import pywintypes  # type: ignore[import-untyped]
import win32api  # type: ignore[import-untyped]
import win32con  # type: ignore[import-untyped]
import win32file  # type: ignore[import-untyped]
import win32gui  # type: ignore[import-untyped]
import win32process  # type: ignore[import-untyped]
from win32com.shell import shell  # type: ignore[import-untyped]

from desktop_helper.control import ControlError
from desktop_helper.explorer import Operation, Target
from desktop_helper.uia import UiaUnavailable, downloads_windows


@contextmanager
def _com() -> Iterator[None]:
    try:
        pythoncom.CoInitialize()
        try:
            yield
        finally:
            pythoncom.CoUninitialize()
    except (pywintypes.error, pywintypes.com_error, OSError, UiaUnavailable):
        raise ControlError("Windows could not verify the Explorer action.") from None


def _folder() -> Path:
    folder = Path(shell.SHGetKnownFolderPath(shell.FOLDERID_Downloads))
    if (
        not folder.is_absolute()
        or win32file.GetDriveType(folder.anchor) != win32con.DRIVE_FIXED
        or folder.resolve(strict=True) != folder
        or not folder.is_dir()
        or any(
            entry.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
            for entry in (folder, *folder.parents)
        )
    ):
        raise ControlError("The Downloads known folder is unavailable.")
    return folder


def _identity(window: int) -> tuple[int, str]:
    _, pid = win32process.GetWindowThreadProcessId(window)
    process = win32api.OpenProcess(0x1000, False, pid)
    try:
        created = win32process.GetProcessTimes(process)["CreationTime"].isoformat()
        return int(pid), str(created)
    finally:
        process.Close()


def _can_minimize(window: int) -> bool:
    return bool(
        win32gui.IsWindow(window)
        and win32gui.GetClassName(window) == "CabinetWClass"
        and win32gui.IsWindowVisible(window)
        and win32gui.IsWindowEnabled(window)
        and not win32gui.IsIconic(window)
        and win32gui.GetWindowLong(window, win32con.GWL_STYLE) & win32con.WS_MINIMIZEBOX
    )


def resolve(operation: Operation) -> Target | None:
    with _com():
        folder = _folder()
        if operation == "open_downloads":
            return Target(operation, folder)
        windows = downloads_windows(require_complete=True)
        if len(windows) != 1:
            return None
        (window,) = windows
        if not _can_minimize(window):
            return None
        pid, created = _identity(window)
        return Target(operation, folder, window, pid, created)


class InputDesktop:
    def __init__(self) -> None:
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._user32.OpenInputDesktop.argtypes = [
            wintypes.DWORD,
            wintypes.BOOL,
            wintypes.DWORD,
        ]
        self._user32.OpenInputDesktop.restype = wintypes.HANDLE
        self._user32.GetUserObjectInformationW.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.LPDWORD,
        ]
        self._user32.CloseDesktop.argtypes = [wintypes.HANDLE]

    def sample(self, target: Target) -> tuple[int, ...] | None:
        desktop = self._user32.OpenInputDesktop(0, False, 0x0001)
        if not desktop:
            return None
        try:
            name = ctypes.create_unicode_buffer(64)
            if (
                not self._user32.GetUserObjectInformationW(
                    desktop, 2, name, ctypes.sizeof(name), None
                )
                or name.value.casefold() != "default"
            ):
                return None
            foreground = win32gui.GetForegroundWindow()
            if not foreground:
                return None
            last_input = win32api.GetLastInputInfo()
            window = target.window
            if window is None:
                return foreground, last_input
            if (
                foreground != window
                or not _can_minimize(window)
                or _identity(window) != (target.process, target.created)
            ):
                return None
            return foreground, last_input, *win32gui.GetWindowRect(window)
        except (pywintypes.error, OSError):
            return None
        finally:
            self._user32.CloseDesktop(desktop)


def execute(target: Target, before_dispatch: Callable[[], None]) -> str:
    with _com():
        if target.operation == "open_downloads":
            if _folder() != target.path:
                return "target_changed"
            if downloads_windows(require_complete=True):
                return "already_open"
            executable = Path(os.environ["SystemRoot"]) / "explorer.exe"
            before_dispatch()
            subprocess.Popen(
                [str(executable), str(target.path)],
                shell=False,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            deadline = monotonic() + 2
            while monotonic() < deadline:
                if _folder() == target.path and downloads_windows(
                    require_complete=True
                ):
                    return "opened"
                sleep(0.1)
        elif (window := target.window) is not None:
            before_dispatch()
            win32gui.SendMessageTimeout(
                window,
                win32con.WM_SYSCOMMAND,
                win32con.SC_MINIMIZE,
                0,
                0x0001 | 0x0002 | 0x0020,
                500,
            )
            if _identity(window) == (
                target.process,
                target.created,
            ) and win32gui.IsIconic(window):
                return "minimized"
    return "unconfirmed"
