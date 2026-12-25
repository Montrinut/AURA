"""Single-action desktop control with an expiring ownership lease."""

import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import Literal
from uuid import uuid4

Command = Literal["state", "heartbeat", "toggle", "takeover", "stop"]
COMMANDS: tuple[Command, ...] = ("state", "heartbeat", "toggle", "takeover", "stop")
Owner = Literal["NONE", "HUMAN", "AI"]
LEASE_SECONDS = 5.0
APPROVAL_SECONDS = 30.0


class ControlError(RuntimeError):
    """The scoped action could not be performed safely."""


@dataclass(frozen=True)
class Target:
    window: int
    checkbox: int
    process: int
    created: str


@dataclass(frozen=True)
class Focus:
    last_input: int
    geometry: tuple[int, ...]


def audit_sink(path: Path) -> Callable[[dict[str, object]], None]:
    def write(record: dict[str, object]) -> None:
        path.parent.mkdir(exist_ok=True)
        event = {"at": datetime.now(UTC).isoformat(), **record}
        with path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(event) + "\n")
            stream.flush()
            os.fsync(stream.fileno())

    return write


class Controller:
    def __init__(
        self,
        target: Target,
        *,
        allow_click: bool,
        sample: Callable[[], Focus | None],
        action: Callable[[Callable[[str], None], bool], str],
        audit: Callable[[dict[str, object]], None],
        launch: Callable[[Callable[[], None]], None],
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._target = target
        self._allow_click = allow_click
        self._sample = sample
        self._action = action
        self._audit = audit
        self._launch = launch
        self._clock = clock
        self._lock = Lock()
        self._owner: Owner = "NONE"
        self._stopped = False
        self._action_unconfirmed = False
        self._used = False
        self._armed = False
        self._approval = str(uuid4())
        self._focus: Focus | None = None
        self._expires = 0.0
        self._absolute_deadline = 0.0

    def _record(self, event: str, **fields: str) -> None:
        self._audit(
            {
                "event": event,
                "approval": self._approval,
                "action": "toggle_checkbox",
                "window": self._target.window,
                "checkbox": self._target.checkbox,
                "process": self._target.process,
                **fields,
            }
        )

    def arm(self) -> bool:
        """Grant one lease at the end of the host's explicit handoff."""
        with self._lock:
            if self._armed or self._stopped or self._owner == "HUMAN":
                return False
            self._armed = True
            self._focus = self._sample()
            if self._focus is None:
                return False
            self._record(
                "approved",
                fallback="checkbox_click" if self._allow_click else "disabled",
            )
            now = self._clock()
            self._absolute_deadline = now + APPROVAL_SECONDS
            self._expires = now + LEASE_SECONDS
            self._owner = "AI"
            return True

    def _refresh(self) -> None:
        if self._owner != "AI":
            return
        focus = self._sample()
        if focus is None or focus != self._focus:
            self._owner = "HUMAN"
        elif self._clock() >= self._expires:
            self._owner = "NONE"

    def tick(self) -> None:
        with self._lock:
            self._refresh()

    def command(self, command: Command) -> dict[str, str | bool]:
        start = False
        accepted = False
        with self._lock:
            if command == "stop":
                self._stopped = True
                self._owner = "HUMAN"
                accepted = True
            elif command == "takeover":
                self._owner = "HUMAN"
                accepted = True
            else:
                self._refresh()
                if command == "state":
                    accepted = True
                elif self._owner == "AI" and command == "heartbeat":
                    self._expires = min(
                        self._absolute_deadline, self._clock() + LEASE_SECONDS
                    )
                    accepted = True
                elif self._owner == "AI" and command == "toggle" and not self._used:
                    self._used = True
                    start = accepted = True
            result: dict[str, str | bool] = {
                "owner": self._owner,
                "stopped": self._stopped,
                "accepted": accepted,
                "action_unconfirmed": self._action_unconfirmed,
            }
        if start:
            self._launch(self._execute)
        return result

    def _before_dispatch(self, mechanism: str) -> None:
        with self._lock:
            self._refresh()
            if self._owner != "AI":
                raise ControlError("Ownership was revoked.")
        self._record("dispatch", mechanism=mechanism)
        # The audit flush can take time. Check again immediately before the native call.
        with self._lock:
            self._refresh()
            if self._owner != "AI":
                raise ControlError("Ownership was revoked.")
            self._action_unconfirmed = True

    def _execute(self) -> None:
        outcome = "failed_or_unconfirmed"
        try:
            outcome = self._action(self._before_dispatch, self._allow_click)
        except (ControlError, OSError):
            pass
        finally:
            with self._lock:
                if self._owner == "AI":
                    self._owner = "NONE"
                if outcome == "confirmed_toggled":
                    self._action_unconfirmed = False
            try:
                self._record("finished", outcome=outcome)
            except OSError:
                print(
                    "AURA desktop control could not write the completion record.",
                    flush=True,
                )
