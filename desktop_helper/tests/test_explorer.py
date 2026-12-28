from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest

from desktop_helper.explorer import ExplorerController, Target


@pytest.mark.parametrize(
    "change,expected",
    [
        ("none", "minimized"),
        ("stop", "revoked"),
        ("cancel", "revoked"),
        ("takeover", "revoked"),
        ("input", "revoked"),
        ("switched", "target_changed"),
        ("deadline", "revoked"),
        ("native_failure", "unconfirmed"),
    ],
)
def test_one_shot_target_and_dispatch_guard(change, expected):
    selected = Target("minimize_downloads", Path("C:/Downloads"), 123, 456, "process")
    identity = selected
    sample = (123, 100)
    now = 0.0
    audit = []
    scheduled = []
    native_calls = []
    task = uuid4()

    def record(event):
        nonlocal identity, sample, now
        audit.append(event)
        if event["event"] != "explorer_dispatch_intent":
            return
        # A stop or human input can arrive while the audit record is being flushed.
        if change == "stop":
            assert controller.control("stop")["stopped"] is True
        elif change == "takeover":
            controller.control("takeover")
        elif change == "cancel":
            controller.request("cancel", task, selected.operation)
        elif change == "input":
            sample = (123, 101)
        elif change == "switched":
            identity = replace(selected, window=999)
        elif change == "deadline":
            now = 9.0

    def execute(target, guard):
        assert target == selected
        guard()
        native_calls.append(target.window)
        assert controller.control("state")["action_unconfirmed"] is True
        if change == "native_failure":
            assert controller.control("stop")["action_unconfirmed"] is True
            raise OSError("The native result was lost.")
        return "minimized"

    controller = ExplorerController(
        resolve=lambda op: identity,
        sample=lambda target: sample,
        execute=execute,
        audit=record,
        launch=scheduled.append,
        clock=lambda: now,
    )
    assert (
        controller.request("run", task, selected.operation)["status"]
        == "target_changed"
    )
    assert (
        controller.request("preview", task, selected.operation)["status"] == "preparing"
    )
    scheduled.pop()()
    assert controller.request("state", task, selected.operation) == {
        "status": "ready",
        "window": 123,
    }
    assert (
        controller.request("run", task, "open_downloads")["status"] == "target_changed"
    )
    assert controller.request("run", task, selected.operation)["status"] == "running"
    scheduled.pop()()
    assert controller.request("state", task, selected.operation)["status"] == expected
    assert native_calls == ([123] if change in {"none", "native_failure"} else [])
    assert audit[-1]["outcome"] == expected
    controller.request("run", task, selected.operation)
    assert not scheduled


def test_expired_ticket_cannot_start():
    target = Target("open_downloads", Path("C:/Downloads"))
    now = 0.0
    controller = ExplorerController(
        resolve=lambda op: target,
        sample=lambda target: (1, 2),
        execute=lambda *_: pytest.fail("Expired ticket was dispatched"),
        audit=lambda event: None,
        launch=lambda run: run(),
        clock=lambda: now,
    )
    task = uuid4()
    controller.request("preview", task, target.operation)
    now = 611.0
    assert (
        controller.request("run", task, target.operation)["status"] == "target_changed"
    )
