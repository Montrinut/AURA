from collections.abc import Callable

import pytest

from desktop_helper import control
from desktop_helper.control import (
    APPROVAL_SECONDS,
    LEASE_SECONDS,
    ControlError,
    Controller,
    Focus,
)

TARGET = control.Target(
    window=10, checkbox=20, process=30, created="2026-01-01T00:00:00"
)
FOCUS = Focus(last_input=100, geometry=(1, 2, 3, 4))


class Harness:
    def __init__(self, *, allow_click: bool = False) -> None:
        self.now = 1000.0
        self.focus: Focus | None = FOCUS
        self.records: list[dict[str, object]] = []
        self.audit_error: Callable[[dict[str, object]], bool] = lambda record: False
        self.dispatched: list[str] = []
        self.before_native: Callable[[], None] = lambda: None
        self.launched = 0
        self.controller = Controller(
            TARGET,
            allow_click=allow_click,
            sample=lambda: self.focus,
            action=self._action,
            audit=self._audit,
            launch=self._launch,
            clock=lambda: self.now,
        )

    def _audit(self, record: dict[str, object]) -> None:
        if self.audit_error(record):
            raise OSError("disk full")
        self.records.append(record)

    def _launch(self, run: Callable[[], None]) -> None:
        self.launched += 1
        run()

    def _action(self, before_dispatch: Callable[[str], None], allow_click: bool) -> str:
        before_dispatch("uia_toggle")
        self.before_native()
        self.dispatched.append("uia_toggle")
        return "confirmed_toggled"

    def events(self) -> list[object]:
        return [record["event"] for record in self.records]


def test_default_owner_is_none_and_nothing_is_accepted():
    harness = Harness()
    for command in ("heartbeat", "toggle"):
        assert harness.controller.command(command)["accepted"] is False  # type: ignore[arg-type]
    assert harness.controller.command("state") == {
        "owner": "NONE",
        "stopped": False,
        "accepted": True,
        "action_unconfirmed": False,
    }
    assert harness.records == [] and harness.dispatched == []


def test_arm_grants_one_audited_lease():
    harness = Harness()
    assert harness.controller.arm() is True
    assert harness.events() == ["approved"]
    assert harness.records[0]["fallback"] == "disabled"
    assert harness.controller.command("state")["owner"] == "AI"
    assert harness.controller.arm() is False


def test_arm_fails_closed_without_focus_or_audit_and_cannot_be_retried():
    harness = Harness()
    harness.focus = None
    assert harness.controller.arm() is False
    harness.focus = FOCUS
    assert harness.controller.arm() is False
    assert harness.controller.command("toggle")["accepted"] is False

    failing = Harness()
    failing.audit_error = lambda record: True
    with pytest.raises(OSError):
        failing.controller.arm()
    assert failing.controller.command("state")["owner"] == "NONE"
    assert failing.controller.arm() is False


def test_toggle_runs_once_with_audit_before_dispatch_then_releases_control():
    harness = Harness()
    harness.controller.arm()
    assert harness.controller.command("toggle")["accepted"] is True
    assert harness.dispatched == ["uia_toggle"]
    assert harness.events() == ["approved", "dispatch", "finished"]
    assert harness.records[-1]["outcome"] == "confirmed_toggled"
    assert harness.controller.command("state")["owner"] == "NONE"
    assert harness.controller.command("toggle")["accepted"] is False
    assert harness.launched == 1


def test_stale_lease_releases_control():
    harness = Harness()
    harness.controller.arm()
    harness.now += LEASE_SECONDS
    assert harness.controller.command("toggle")["accepted"] is False
    assert harness.controller.command("state")["owner"] == "NONE"
    assert harness.dispatched == []


def test_heartbeat_extends_lease_but_not_past_the_approval_deadline():
    harness = Harness()
    harness.controller.arm()
    for _ in range(3):
        harness.now += LEASE_SECONDS - 1
        assert harness.controller.command("heartbeat")["accepted"] is True
    assert harness.controller.command("state")["owner"] == "AI"
    harness.now += LEASE_SECONDS - 1
    assert harness.controller.command("heartbeat")["accepted"] is True
    harness.now = 1000.0 + APPROVAL_SECONDS
    assert harness.controller.command("state")["owner"] == "NONE"
    assert harness.controller.command("heartbeat")["accepted"] is False


@pytest.mark.parametrize(
    "changed",
    [None, Focus(101, FOCUS.geometry), Focus(100, (9, 9, 9, 9))],
    ids=["focus-lost", "human-input", "window-moved"],
)
def test_human_activity_or_focus_change_takes_control_permanently(changed):
    harness = Harness()
    harness.controller.arm()
    harness.focus = changed
    assert harness.controller.command("toggle")["accepted"] is False
    assert harness.controller.command("state")["owner"] == "HUMAN"
    harness.focus = FOCUS
    assert harness.controller.command("heartbeat")["accepted"] is False
    assert harness.controller.command("state")["owner"] == "HUMAN"
    assert harness.dispatched == []


def test_tick_detects_human_input_without_a_command():
    harness = Harness()
    harness.controller.arm()
    harness.focus = Focus(101, FOCUS.geometry)
    harness.controller.tick()
    assert harness.controller.command("state")["owner"] == "HUMAN"


def test_takeover_is_final_and_blocks_actions():
    harness = Harness()
    harness.controller.arm()
    result = harness.controller.command("takeover")
    assert result["owner"] == "HUMAN" and result["accepted"] is True
    assert harness.controller.command("toggle")["accepted"] is False
    assert harness.dispatched == []


def test_stop_latches_and_blocks_arm_and_toggle():
    harness = Harness()
    harness.controller.arm()
    result = harness.controller.command("stop")
    assert result == {
        "owner": "HUMAN",
        "stopped": True,
        "accepted": True,
        "action_unconfirmed": False,
    }
    assert harness.controller.command("toggle")["accepted"] is False
    assert harness.controller.command("state")["stopped"] is True

    early = Harness()
    early.controller.command("stop")
    assert early.controller.arm() is False
    assert early.records == []


def test_audit_failure_blocks_dispatch():
    harness = Harness()
    harness.controller.arm()
    harness.audit_error = lambda record: record["event"] == "dispatch"
    harness.controller.command("toggle")
    assert harness.dispatched == []
    assert harness.events() == ["approved", "finished"]
    assert harness.records[-1]["outcome"] == "failed_or_unconfirmed"


def test_revocation_while_the_audit_flushes_aborts_before_the_native_call():
    harness = Harness()
    harness.controller.arm()

    def revoke(record: dict[str, object]) -> bool:
        if record["event"] == "dispatch":
            harness.controller.command("stop")
        return False

    harness.audit_error = revoke
    harness.controller.command("toggle")
    assert harness.dispatched == []
    assert harness.records[-1]["outcome"] == "failed_or_unconfirmed"
    assert harness.controller.command("stop")["action_unconfirmed"] is False


def test_stop_reports_dispatched_action_until_its_outcome_is_confirmed():
    harness = Harness()
    ctrl = harness.controller
    assert ctrl.arm()

    def stop_during_native_dispatch() -> None:
        stopped = ctrl.command("stop")
        assert stopped["owner"] == "HUMAN" and stopped["stopped"] is True
        assert stopped["action_unconfirmed"] is True
        assert ctrl.command("toggle")["accepted"] is False

    harness.before_native = stop_during_native_dispatch
    ctrl.command("toggle")
    assert harness.dispatched == ["uia_toggle"]
    assert ctrl.command("state")["action_unconfirmed"] is False
    assert ctrl.command("state")["stopped"] is True


def test_native_failure_is_recorded_and_releases_control():
    harness = Harness()
    harness.controller.arm()

    def fail(before_dispatch: Callable[[str], None], allow_click: bool) -> str:
        before_dispatch("uia_toggle")
        raise ControlError("not confirmed")

    harness.controller._action = fail
    harness.controller.command("toggle")
    assert harness.records[-1]["outcome"] == "failed_or_unconfirmed"
    assert harness.controller.command("state")["owner"] == "NONE"
    assert harness.controller.command("stop")["action_unconfirmed"] is True


def test_audit_sink_appends_flushed_json_lines(tmp_path):
    path = tmp_path / "logs" / "control.jsonl"
    write = control.audit_sink(path)
    write({"event": "approved"})
    write({"event": "finished"})
    lines = path.read_text(encoding="utf-8").splitlines()
    assert [__import__("json").loads(line)["event"] for line in lines] == [
        "approved",
        "finished",
    ]
