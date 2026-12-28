"""Bounded, on-demand UI Automation views for the Windows desktop helper."""

import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from time import monotonic
from typing import Any, Literal, Protocol, cast

type View = Literal["windows", "focused", "tree", "downloads"]
type Bounds = tuple[int, int, int, int]

VIEWS: tuple[View, ...] = ("windows", "focused", "tree", "downloads")
MAX_REPLY_BYTES = 8192
MAX_NODES = 48
MAX_DEPTH = 4
MAX_ANCESTORS = 20
MAX_CALLS = 1024
MAX_LABEL = 120
CHILD_TIMEOUT = 3.0
_PROVIDER_TIMEOUT_MS = 600

# UIA control type IDs. Only these structural labels may be read by name.
_NAMED_ROLES = {
    50000: "button",
    50002: "check_box",
    50005: "hyperlink",
    50008: "list",
    50009: "menu",
    50010: "menu_bar",
    50011: "menu_item",
    50013: "radio_button",
    50018: "tab",
    50019: "tab_item",
    50021: "tool_bar",
    50023: "tree",
    50032: "window",
}
_OTHER_ROLES = {
    50003: "combo_box",
    50004: "edit",
    50006: "image",
    50007: "list_item",
    50014: "scroll_bar",
    50020: "text",
    50025: "custom",
    50026: "group",
    50030: "document",
    50033: "pane",
}


class UiaUnavailable(RuntimeError):
    """A requested UIA property or view could not be read."""


class _BudgetReached(Exception):
    pass


class Provider(Protocol):
    def desktop(self) -> object: ...
    def focused(self) -> object | None: ...
    def foreground(self) -> object | None: ...
    def parent(self, node: object) -> object | None: ...
    def first_child(self, node: object) -> object | None: ...
    def next_sibling(self, node: object) -> object | None: ...
    def same(self, first: object, second: object) -> bool: ...
    def password(self, node: object) -> bool | None: ...
    def role(self, node: object) -> int: ...
    def name(self, node: object) -> str: ...
    def bounds(self, node: object) -> Bounds: ...


def _encode(result: dict[str, object]) -> bytes:
    return json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8", errors="replace"
    )


def error_reply(reason: str) -> bytes:
    return _encode({"version": 1, "error": reason})


def confirm_unprotected(
    provider: Provider,
    node: object,
    desktop: object,
    call: Callable[..., Any] | None = None,
) -> bool:
    same = (
        provider.same
        if call is None
        else lambda first, second: call(provider.same, first, second)
    )
    password = (
        provider.password
        if call is None
        else lambda item: call(provider.password, item)
    )
    parent = (
        provider.parent if call is None else lambda item: call(provider.parent, item)
    )
    current = node
    for depth in range(MAX_ANCESTORS):
        if same(current, desktop):
            return depth > 0
        if password(current) is not False:
            return False
        ancestor = parent(current)
        if ancestor is None:
            return False
        current = ancestor
    return False


class _Reader:
    def __init__(self, provider: Provider, view: View) -> None:
        self.provider = provider
        self.deadline = monotonic() + 1.5
        self.calls = 0
        self.visits = 0
        self.elements: list[dict[str, object]] = []
        self.result: dict[str, object] = {
            "version": 1,
            "view": view,
            "elements": self.elements,
            "truncated": False,
        }

    def _call[T, **P](
        self, call: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs
    ) -> T:
        if self.calls >= MAX_CALLS or monotonic() >= self.deadline:
            raise _BudgetReached
        self.calls += 1
        return call(*args, **kwargs)

    def _safe(self, node: object, desktop: object) -> bool:
        return confirm_unprotected(self.provider, node, desktop, self._call)

    def _visit(
        self, node: object, desktop: object, depth: int, *, windows: bool = False
    ) -> bool:
        if self.visits >= MAX_NODES:
            raise _BudgetReached
        self.visits += 1
        try:
            if not self._safe(node, desktop):
                return False
            role_id = self._call(self.provider.role, node)
            if windows and role_id != 50032:
                return False
            role = _NAMED_ROLES.get(role_id) or _OTHER_ROLES.get(role_id, "control")
            item: dict[str, object] = {"role": role, "depth": depth}
            if role_id in _NAMED_ROLES:
                # Never read names of input or document controls. Recheck
                # protection immediately before querying an allowed label.
                if not self._safe(node, desktop):
                    return False
                raw = self._call(self.provider.name, node)
                item["name"] = "".join(
                    char for char in raw[:MAX_LABEL] if char.isprintable()
                )
            item["bounds"] = self._call(self.provider.bounds, node)
        except UiaUnavailable:
            return False
        self.elements.append(item)
        if len(_encode(self.result)) > MAX_REPLY_BYTES:
            self.elements.pop()
            raise _BudgetReached
        return True

    def _siblings(
        self, node: object | None, desktop: object, *, depth: int, windows: bool
    ) -> None:
        while node is not None:
            if windows:
                self._visit(node, desktop, depth, windows=True)
            else:
                self._tree(node, desktop, depth)
            node = self._call(self.provider.next_sibling, node)

    def _tree(self, node: object, desktop: object, depth: int) -> None:
        if not self._visit(node, desktop, depth):
            return
        child = self._call(self.provider.first_child, node)
        if child is None:
            return
        if depth >= MAX_DEPTH:
            self.result["truncated"] = True
        else:
            self._siblings(child, desktop, depth=depth + 1, windows=False)

    def capture(self, view: View) -> bytes:
        try:
            desktop = self._call(self.provider.desktop)
            if view == "windows":
                first = self._call(self.provider.first_child, desktop)
                self._siblings(first, desktop, depth=0, windows=True)
            elif view == "focused":
                focused = self._call(self.provider.focused)
                if focused is not None:
                    self._visit(focused, desktop, 0)
            elif view == "tree":
                foreground = self._call(self.provider.foreground)
                if foreground is not None:
                    self._tree(foreground, desktop, 0)
        except _BudgetReached:
            self.result["truncated"] = True
        except UiaUnavailable:
            return error_reply("uia_unavailable")
        return _encode(self.result)


def capture(provider: Provider, view: View) -> bytes:
    return _Reader(provider, view).capture(view)


_EXPLORER_COMMAND_ROLES = {
    50000: "button",
    50009: "menu",
    50010: "menu_bar",
    50011: "menu_item",
    50031: "button",
}
_EXPLORER_CONTAINERS = {
    50009,
    50010,
    50011,
    50021,
    50025,
    50026,
    50032,
    50033,
    50037,
}
# Only fixed command captions. Explorer can put user data in dynamic UIA labels.
_EXPLORER_CAPTIONS = frozenset(
    {
        "system",
        "minimize",
        "maximize",
        "restore",
        "close",
        "back",
        "forward",
        "up",
        "refresh",
        "new",
        "sort",
        "view",
        "see more",
        "cut",
        "copy",
        "paste",
        "rename",
        "share",
        "delete",
        "properties",
        "options",
        "ย่อ",
        "ขยาย",
        "ปิด",
        "ย้อนกลับ",
        "ไปข้างหน้า",
        "ขึ้น",
        "รีเฟรช",
        "ใหม่",
        "เรียงลำดับ",
        "มุมมอง",
        "ดูเพิ่มเติม",
        "ตัด",
        "คัดลอก",
        "วาง",
        "เปลี่ยนชื่อ",
        "แชร์",
        "ลบ",
        "คุณสมบัติ",
        "ตัวเลือก",
    }
)


class _DownloadsReader(_Reader):
    def _commands(self, node: object, desktop: object, depth: int) -> None:
        if self.visits >= MAX_NODES:
            raise _BudgetReached
        self.visits += 1
        role = self._call(self.provider.role, node)
        if role in _EXPLORER_COMMAND_ROLES and self._safe(node, desktop):
            label = self._call(self.provider.name, node).strip()
            if label.rstrip(".…").casefold() in _EXPLORER_CAPTIONS:
                item: dict[str, object] = {
                    "role": _EXPLORER_COMMAND_ROLES[role],
                    "name": label[:MAX_LABEL],
                }
                if item not in self.elements:
                    self.elements.append(item)
        if role not in _EXPLORER_CONTAINERS:
            return
        child = self._call(self.provider.first_child, node)
        if depth >= 8:
            if child is not None:
                self.result["truncated"] = True
            return
        while child is not None:
            try:
                self._commands(child, desktop, depth + 1)
            except UiaUnavailable:
                pass
            child = self._call(self.provider.next_sibling, child)

    def read_commands(self, root: object) -> bytes:
        try:
            desktop = self._call(self.provider.desktop)
            self._commands(root, desktop, 0)
        except _BudgetReached:
            self.result["truncated"] = True
        except UiaUnavailable:
            return error_reply("uia_unavailable")
        return _encode(self.result)


def downloads_commands(
    provider: "WindowsProvider", identify: Callable[[], int | None]
) -> bytes:
    handle = identify()
    if handle is None:
        return error_reply("downloads_not_found")
    root = provider.from_handle(handle)
    if root is None:
        return error_reply("downloads_not_found")
    result = _DownloadsReader(provider, "downloads").read_commands(root)
    return result if identify() == handle else error_reply("downloads_not_found")


def _downloads_window() -> int | None:
    """Find the one visible Explorer window whose active location is Downloads."""
    matches = downloads_windows()
    return next(iter(matches)) if len(matches) == 1 else None


def downloads_windows(*, require_complete: bool = False) -> set[int]:
    """Return visible Explorer windows at the Downloads known folder."""
    import pywintypes  # type: ignore[import-untyped]
    import win32com.client  # type: ignore[import-untyped]
    import win32gui  # type: ignore[import-untyped]
    from win32com.shell import shell  # type: ignore[import-untyped]

    downloads = Path(shell.SHGetKnownFolderPath(shell.FOLDERID_Downloads))
    windows = win32com.client.Dispatch("Shell.Application").Windows()
    matches: set[int] = set()
    count = int(windows.Count)
    if require_complete and count > MAX_NODES:
        raise UiaUnavailable("Too many Explorer windows to verify the target.")
    for index in range(min(count, MAX_NODES)):
        try:
            item = windows.Item(index)
            handle = int(item.HWND)
            if (
                not handle
                or not win32gui.IsWindowVisible(handle)
                or win32gui.IsIconic(handle)
                or win32gui.GetClassName(handle) != "CabinetWClass"
                or Path(item.FullName)
                != Path(os.environ["SystemRoot"]) / "explorer.exe"
            ):
                continue
            if Path(item.Document.Folder.Self.Path) != downloads:
                continue
            title, label = win32gui.GetWindowText(handle), str(item.LocationName)
            if label and (title == label or title.startswith(label + " - ")):
                matches.add(handle)
        except (
            pywintypes.com_error,
            pywintypes.error,
            AttributeError,
            TypeError,
            ValueError,
        ):
            if require_complete:
                raise UiaUnavailable("An Explorer window could not be verified.") from None
            continue
    return matches


class WindowsProvider:
    """Small UIA COM surface with no control patterns or value methods."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise UiaUnavailable("Windows UI Automation is unavailable.")
        try:
            from _ctypes import COMError

            import win32gui
            from comtypes.client import CreateObject, GetModule
        except ImportError as error:
            raise UiaUnavailable("Windows UI Automation is unavailable.") from error
        try:
            library = GetModule(
                str(
                    Path(os.environ["SystemRoot"]) / "System32" / "UIAutomationCore.dll"
                )
            )
            self.library = library
            self._uia: Any = CreateObject(
                library.CUIAutomation, interface=library.IUIAutomation
            )
            try:
                settings = self._uia.QueryInterface(library.IUIAutomation2)
                settings.ConnectionTimeout = _PROVIDER_TIMEOUT_MS
                settings.TransactionTimeout = _PROVIDER_TIMEOUT_MS
            except (COMError, AttributeError):
                # The child deadline also covers providers without UIA2.
                pass
            self._raw: Any = self._uia.RawViewWalker
            self._control: Any = self._uia.ControlViewWalker
        except (COMError, OSError, AttributeError, KeyError) as error:
            raise UiaUnavailable("Windows UI Automation is unavailable.") from error
        self._com_error = COMError
        self._foreground = win32gui.GetForegroundWindow

    def _read[T](self, call: Callable[[], T]) -> T:
        try:
            return call()
        except (self._com_error, OSError, AttributeError) as error:
            raise UiaUnavailable("The UIA element is unavailable.") from error

    def desktop(self) -> object:
        return cast(object, self._read(self._uia.GetRootElement))

    def focused(self) -> object | None:
        return self._read(self._uia.GetFocusedElement) or None

    def foreground(self) -> object | None:
        handle = self._foreground()
        return self.from_handle(handle) if handle else None

    def from_handle(self, handle: int) -> object | None:
        return self._read(lambda: self._uia.ElementFromHandle(handle)) or None

    def parent(self, node: object) -> object | None:
        return self._read(lambda: self._raw.GetParentElement(node)) or None

    def first_child(self, node: object) -> object | None:
        return self._read(lambda: self._control.GetFirstChildElement(node)) or None

    def next_sibling(self, node: object) -> object | None:
        return self._read(lambda: self._control.GetNextSiblingElement(node)) or None

    def same(self, first: object, second: object) -> bool:
        return bool(self._read(lambda: self._uia.CompareElements(first, second)))

    def password(self, node: Any) -> bool | None:
        value = self._read(lambda: node.GetCurrentPropertyValueEx(30019, True))
        return value if type(value) is bool else None

    def role(self, node: Any) -> int:
        return int(self._read(lambda: node.CurrentControlType))

    def name(self, node: Any) -> str:
        return str(self._read(lambda: node.CurrentName))

    def bounds(self, node: Any) -> Bounds:
        rect = self._read(lambda: node.CurrentBoundingRectangle)
        return int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)


def capture_in_child(view: View) -> bytes:
    if sys.platform != "win32":
        return error_reply("uia_unavailable")
    try:
        child = subprocess.run(
            [sys.executable, "-E", "-s", "-m", "desktop_helper.uia", view],
            cwd=Path(__file__).resolve().parents[1],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            shell=False,
            check=False,
            timeout=CHILD_TIMEOUT,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        return error_reply("uia_timeout")
    except OSError:
        return error_reply("uia_unavailable")
    if child.returncode or not 1 <= len(child.stdout) <= MAX_REPLY_BYTES:
        return error_reply("uia_unavailable")
    return child.stdout


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in VIEWS:
        raise SystemExit(2)
    sys.coinit_flags = 0  # type: ignore[attr-defined]  # COINIT_MULTITHREADED
    try:
        provider = WindowsProvider()
        if sys.argv[1] == "downloads":
            payload = downloads_commands(provider, _downloads_window)
        else:
            payload = capture(provider, sys.argv[1])
    except UiaUnavailable:
        payload = error_reply("uia_unavailable")
    sys.stdout.buffer.write(payload)
