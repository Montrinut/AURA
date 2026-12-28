import json
import subprocess
import sys
from dataclasses import dataclass, field
from queue import Queue
from threading import Event, Thread

import pytest

from desktop_helper import uia


@dataclass(eq=False)
class Node:
    role: int
    label: str = ""
    password: bool | None = False
    parent: "Node | None" = None
    children: list["Node"] = field(default_factory=list)

    def add(self, *nodes: "Node") -> "Node":
        for node in nodes:
            node.parent = self
            self.children.append(node)
        return self


class Fixture:
    def __init__(self, desktop, window, focus=None):
        self.root = desktop
        self.window = window
        self.focus = focus
        self.calls = []

    def desktop(self):
        return self.root

    def foreground(self):
        return self.window

    def focused(self):
        return self.focus

    def same(self, first, second):
        return first is second

    def parent(self, node):
        return node.parent

    def next_sibling(self, node):
        remaining = node.parent.children
        position = remaining.index(node) + 1
        return remaining[position] if position < len(remaining) else None

    def password(self, node):
        return node.password

    def first_child(self, node):
        self.calls.append(("children", node))
        return node.children[0] if node.children else None

    def role(self, node):
        self.calls.append(("role", node))
        return node.role

    def name(self, node):
        self.calls.append(("name", node))
        return node.label

    def bounds(self, node):
        self.calls.append(("bounds", node))
        return (0, 1, 20, 30)


def test_downloads_view_reads_only_known_structural_commands():
    button = Node(50000, "Sort")
    secret = Node(50000, "Synthetic private item")
    file_control = Node(50000, "Delete")
    file_list = Node(50008).add(file_control)
    protected = Node(50000, "Copy", True)
    window = Node(50032).add(Node(50021).add(button, secret, protected), file_list)
    provider = Fixture(Node(50033).add(window), window)
    result = json.loads(
        uia._DownloadsReader(provider, "downloads").read_commands(window)
    )
    assert result["elements"] == [{"role": "button", "name": "Sort"}]
    assert ("children", file_list) not in provider.calls
    assert ("name", protected) not in provider.calls


def test_three_views_omit_input_names_and_prune_password_and_unknown_branches():
    open_button = Node(50000, "Open")
    input_box = Node(50004, "Unsafe to use as a label")
    password_child = Node(50000, "Hidden subtree")
    password = Node(50004, "Password field", True).add(password_child)
    unknown = Node(50032, "Unknown window", None)
    window = Node(50032, "Fixture").add(open_button, input_box, password, unknown)
    root = Node(50033).add(window, Node(50032, "Another fixture"))
    provider = Fixture(root, window, focus=password_child)

    windows = json.loads(uia.capture(provider, "windows"))
    assert [item["name"] for item in windows["elements"]] == [
        "Fixture",
        "Another fixture",
    ]
    focus = json.loads(uia.capture(provider, "focused"))
    assert focus["elements"] == []
    tree = json.loads(uia.capture(provider, "tree"))
    assert [
        (item["depth"], item["role"], item.get("name")) for item in tree["elements"]
    ] == [(0, "window", "Fixture"), (1, "button", "Open"), (1, "edit", None)]
    assert all(tree_item["bounds"] == [0, 1, 20, 30] for tree_item in tree["elements"])
    assert not any(
        node in (password, password_child, unknown) for _, node in provider.calls
    )
    assert ("name", input_box) not in provider.calls


def test_unknown_ancestry_blocks_metadata_and_browser_root_is_not_exported():
    orphan = Node(50000, "Orphan")
    desktop = Node(50033, "Desktop")
    provider = Fixture(desktop, desktop, focus=orphan)
    assert json.loads(uia.capture(provider, "focused"))["elements"] == []
    assert json.loads(uia.capture(provider, "tree"))["elements"] == []
    assert not provider.calls


def test_unavailable_or_cyclic_ancestry_fails_closed():
    orphan = Node(50000, "Not validated")
    parent = Node(50033).add(orphan)
    parent.parent = orphan
    root = Node(50033)

    class BrokenAncestor(Fixture):
        def password(self, node):
            if node is parent:
                raise uia.UiaUnavailable("Synthetic provider loss")
            return super().password(node)

    for fixture_type in (Fixture, BrokenAncestor):
        provider = fixture_type(root, orphan, focus=orphan)
        assert json.loads(uia.capture(provider, "focused"))["elements"] == []
        assert not provider.calls


def test_cyclic_sibling_provider_stops_at_visit_limit():
    window = Node(50032, "Fixture").add(Node(50000, "Button"))
    root = Node(50033).add(window)

    class CyclicSibling(Fixture):
        def next_sibling(self, node):
            return node

    data = json.loads(uia.capture(CyclicSibling(root, window), "tree"))
    assert data["truncated"]
    assert len(data["elements"]) <= uia.MAX_NODES


@pytest.mark.parametrize("mode", ["wide", "deep", "bytes"])
def test_capture_is_bounded_even_if_the_provider_returns_large_trees(mode):
    window = Node(50032, "Fixture")
    root = Node(50033).add(window)
    if mode == "deep":
        node = window
        for _ in range(12):
            child = Node(50000, "nested")
            node.add(child)
            node = child
    else:
        label = "🙂" * 200 if mode == "bytes" else "x"
        window.add(*(Node(50000, label) for _ in range(100)))
    reply = uia.capture(Fixture(root, window), "tree")
    assert len(reply) <= uia.MAX_REPLY_BYTES
    parsed = json.loads(reply)
    assert parsed["truncated"]
    assert len(parsed["elements"]) <= uia.MAX_NODES
    assert max(node["depth"] for node in parsed["elements"]) <= uia.MAX_DEPTH
    assert all(
        len(node.get("name", "")) <= uia.MAX_LABEL for node in parsed["elements"]
    )


@pytest.mark.skipif(sys.platform != "win32", reason="Windows child process")
def test_child_timeout_has_no_captured_output(monkeypatch):
    def expire(argv, **options):
        assert argv[-1] == "windows" and options["shell"] is False
        assert options["timeout"] == uia.CHILD_TIMEOUT
        raise subprocess.TimeoutExpired(argv, uia.CHILD_TIMEOUT, output=b"omit")

    monkeypatch.setattr(uia.subprocess, "run", expire)
    assert json.loads(uia.capture_in_child("windows")) == {
        "version": 1,
        "error": "uia_timeout",
    }


@pytest.mark.skipif(sys.platform != "win32", reason="Native Windows Automation")
def test_native_uia_excludes_a_hidden_synthetic_password_control():
    import win32api
    import win32con
    import win32gui

    handles = Queue()
    stop = Event()

    def create_fixture():
        instance = win32api.GetModuleHandle(None)
        host = win32gui.CreateWindow(
            "Static",
            "AURA synthetic",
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
        field_handle = win32gui.CreateWindow(
            "Edit",
            "",
            win32con.WS_CHILD | win32con.WS_VISIBLE | win32con.ES_PASSWORD,
            10,
            10,
            150,
            25,
            host,
            0,
            instance,
            None,
        )
        button_handle = win32gui.CreateWindow(
            "Button",
            "AURA fixture button",
            win32con.WS_CHILD | win32con.WS_VISIBLE,
            10,
            45,
            150,
            25,
            host,
            0,
            instance,
            None,
        )
        handles.put((host, field_handle, button_handle))
        try:
            while not stop.wait(0.01):
                win32gui.PumpWaitingMessages()
        finally:
            win32gui.DestroyWindow(host)

    thread = Thread(target=create_fixture, daemon=True)
    thread.start()
    try:
        _, field_handle, button_handle = handles.get(timeout=3)

        class SyntheticFocus(uia.WindowsProvider):
            def focused(self):
                return self.from_handle(field_handle)

            def name(self, node):
                pytest.fail("The native password control label was queried.")

        provider = SyntheticFocus()
        control = provider.focused()
        assert control is not None
        assert provider.password(control) is True
        assert json.loads(uia.capture(provider, "focused"))["elements"] == []

        class OrdinaryFocus(uia.WindowsProvider):
            def focused(self):
                return self.from_handle(button_handle)

        ordinary = json.loads(uia.capture(OrdinaryFocus(), "focused"))
        assert [element.get("name") for element in ordinary["elements"]] == [
            "AURA fixture button"
        ]
    finally:
        stop.set()
        thread.join(3)
        assert not thread.is_alive()
