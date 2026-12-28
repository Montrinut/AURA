"""One-shot Explorer tickets and the host revocation boundary."""

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import Literal
from uuid import UUID

from desktop_helper.control import Command, ControlError, Owner

type Operation = Literal["open_downloads", "minimize_downloads"]
type Verb = Literal["preview", "run", "state", "cancel"]
OPERATIONS: tuple[Operation, ...] = ("open_downloads", "minimize_downloads")
VERBS: tuple[Verb, ...] = ("preview", "run", "state", "cancel")
CONFIRMED = frozenset({"opened", "already_open", "minimized"})
STATUSES = CONFIRMED | {
    "preparing",
    "ready",
    "running",
    "busy",
    "unavailable",
    "not_enabled",
    "target_changed",
    "revoked",
    "unconfirmed",
}
TICKET_SECONDS = 610
RUN_SECONDS = 8
_MAX_TICKETS = 32


class _TargetChanged(ControlError):
    pass


@dataclass(frozen=True)
class Target:
    operation: Operation
    path: Path
    window: int | None = None
    process: int | None = None
    created: str | None = None


@dataclass
class _Ticket:
    operation: Operation
    expires: float
    status: str = "preparing"
    target: Target | None = None
    dispatched: bool = False


class ExplorerController:
    def __init__(
        self,
        *,
        resolve: Callable[[Operation], Target | None],
        sample: Callable[[Target], tuple[int, ...] | None],
        execute: Callable[[Target, Callable[[], None]], str],
        audit: Callable[[dict[str, object]], None],
        launch: Callable[[Callable[[], None]], None],
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._resolve = resolve
        self._sample = sample
        self._execute = execute
        self._audit = audit
        self._launch = launch
        self._clock = clock
        self._lock = Lock()
        self._tickets: dict[UUID, _Ticket] = {}
        self._probing = False
        self._running = False
        self._owner: Owner = "NONE"
        self._stopped = False
        self._unconfirmed = False

    def control(self, command: Command) -> dict[str, str | bool]:
        with self._lock:
            if command in ("stop", "takeover"):
                self._owner = "HUMAN"
                self._stopped |= command == "stop"
            return {
                "owner": self._owner,
                "stopped": self._stopped,
                "accepted": command in ("state", "stop", "takeover"),
                "action_unconfirmed": self._unconfirmed,
            }

    def request(
        self, verb: Verb, task: UUID, operation: Operation
    ) -> dict[str, object]:
        work: Callable[[], None] | None = None
        with self._lock:
            now = self._clock()
            self._tickets = {
                key: ticket
                for key, ticket in self._tickets.items()
                if ticket.expires > now or ticket.status == "running"
            }
            ticket = self._tickets.get(task)
            if ticket is not None and ticket.operation != operation:
                return {"status": "target_changed"}
            if verb == "cancel":
                if ticket is not None and ticket.status in {
                    "preparing",
                    "ready",
                    "running",
                }:
                    ticket.status = "unconfirmed" if ticket.dispatched else "revoked"
            elif verb in ("preview", "run") and (
                self._owner == "HUMAN" or self._unconfirmed
            ):
                return {"status": "revoked"}
            elif verb == "preview" and ticket is None:
                if self._probing or self._running or len(self._tickets) >= _MAX_TICKETS:
                    return {"status": "busy"}
                ticket = self._tickets[task] = _Ticket(operation, now + TICKET_SECONDS)
                self._probing = True
                work = partial(self._prepare, ticket)
            elif verb == "run" and ticket is not None and ticket.status == "ready":
                if self._running or self._probing:
                    return {"status": "busy"}
                if (
                    ticket.target is None
                    or (initial := self._sample(ticket.target)) is None
                ):
                    ticket.status = "target_changed"
                    return {"status": ticket.status}
                ticket.status = "running"
                ticket.expires = now + RUN_SECONDS
                self._running = True
                self._owner = "AI"
                work = partial(self._run, task, ticket, initial)
            if ticket is None:
                return {"status": "target_changed"}
            reply: dict[str, object] = {
                "status": ticket.status,
                "window": ticket.target.window if ticket.target else None,
            }
        if work is not None:
            self._launch(work)
        return reply

    def _prepare(self, ticket: _Ticket) -> None:
        target = None
        try:
            target = self._resolve(ticket.operation)
        except (OSError, ControlError):
            pass
        finally:
            with self._lock:
                self._probing = False
                if ticket.status == "preparing":
                    ticket.target = target
                    ticket.status = "ready" if target is not None else "target_changed"

    def _run(self, task: UUID, ticket: _Ticket, initial: tuple[int, ...]) -> None:
        target = ticket.target
        outcome = "target_changed"
        try:
            if target is None:
                return

            def before_dispatch() -> None:
                self._audit(
                    {
                        "event": "explorer_dispatch_intent",
                        "task": str(task),
                        "operation": ticket.operation,
                        "window": target.window,
                    }
                )
                if self._resolve(ticket.operation) != target:
                    raise _TargetChanged("The Explorer target changed.")
                with self._lock:
                    if (
                        self._owner != "AI"
                        or ticket.status != "running"
                        or self._clock() >= ticket.expires
                    ):
                        raise ControlError("Explorer ownership was revoked.")
                    if self._sample(target) != initial:
                        self._owner = "HUMAN"
                        raise ControlError("The host took control.")
                    ticket.dispatched = self._unconfirmed = True

            outcome = self._execute(target, before_dispatch)
        except _TargetChanged:
            outcome = "target_changed"
        except (ControlError, OSError):
            outcome = "unconfirmed" if ticket.dispatched else "revoked"
        finally:
            with self._lock:
                if self._owner == "AI":
                    self._owner = "NONE"
                if outcome in CONFIRMED:
                    self._unconfirmed = False
                ticket.status = outcome
                ticket.expires = self._clock() + TICKET_SECONDS
                self._running = False
            try:
                self._audit(
                    {
                        "event": "explorer_finished",
                        "task": str(task),
                        "operation": ticket.operation,
                        "outcome": outcome,
                    }
                )
            except OSError:
                print(
                    "AURA could not write the Explorer completion record.", flush=True
                )
