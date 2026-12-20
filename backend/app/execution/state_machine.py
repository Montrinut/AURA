"""Pure transition rules for the AURA task lifecycle."""

from enum import StrEnum, auto


class TaskState(StrEnum):
    QUEUED = "QUEUED"
    PLANNING = "PLANNING"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    READY = "READY"
    RUNNING = "RUNNING"
    VERIFYING = "VERIFYING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    TIMED_OUT = "TIMED_OUT"
    DENIED = "DENIED"
    EXPIRED = "EXPIRED"
    CANCEL_REQUESTED = "CANCEL_REQUESTED"
    CANCELLED = "CANCELLED"
    INTERRUPTED = "INTERRUPTED"


class TransitionEvent(StrEnum):
    START_PLANNING = auto()
    REQUIRE_APPROVAL = auto()
    PLAN_READY = auto()
    APPROVE = auto()
    DENY = auto()
    EXPIRE_APPROVAL = auto()
    START_RUNNING = auto()
    START_VERIFYING = auto()
    SUCCEED = auto()
    FAIL = auto()
    TIME_OUT = auto()
    REQUEST_CANCEL = auto()
    CONFIRM_CANCEL = auto()
    INTERRUPT = auto()


class InvalidTransitionError(ValueError):
    """The event is forbidden from the current task state."""


_TRANSITIONS = {
    TaskState.QUEUED: {
        TransitionEvent.START_PLANNING: TaskState.PLANNING,
        TransitionEvent.REQUEST_CANCEL: TaskState.CANCEL_REQUESTED,
        TransitionEvent.INTERRUPT: TaskState.INTERRUPTED,
    },
    TaskState.PLANNING: {
        TransitionEvent.REQUIRE_APPROVAL: TaskState.WAITING_APPROVAL,
        TransitionEvent.PLAN_READY: TaskState.READY,
        TransitionEvent.REQUEST_CANCEL: TaskState.CANCEL_REQUESTED,
        TransitionEvent.INTERRUPT: TaskState.INTERRUPTED,
    },
    TaskState.WAITING_APPROVAL: {
        TransitionEvent.APPROVE: TaskState.READY,
        TransitionEvent.DENY: TaskState.DENIED,
        TransitionEvent.EXPIRE_APPROVAL: TaskState.EXPIRED,
        TransitionEvent.REQUEST_CANCEL: TaskState.CANCEL_REQUESTED,
        TransitionEvent.INTERRUPT: TaskState.INTERRUPTED,
    },
    TaskState.READY: {
        TransitionEvent.START_RUNNING: TaskState.RUNNING,
        TransitionEvent.REQUEST_CANCEL: TaskState.CANCEL_REQUESTED,
        TransitionEvent.INTERRUPT: TaskState.INTERRUPTED,
    },
    TaskState.RUNNING: {
        TransitionEvent.START_VERIFYING: TaskState.VERIFYING,
        TransitionEvent.FAIL: TaskState.FAILED,
        TransitionEvent.TIME_OUT: TaskState.TIMED_OUT,
        TransitionEvent.REQUEST_CANCEL: TaskState.CANCEL_REQUESTED,
        TransitionEvent.INTERRUPT: TaskState.INTERRUPTED,
    },
    TaskState.VERIFYING: {
        TransitionEvent.SUCCEED: TaskState.SUCCEEDED,
        TransitionEvent.FAIL: TaskState.FAILED,
        TransitionEvent.TIME_OUT: TaskState.TIMED_OUT,
        TransitionEvent.REQUEST_CANCEL: TaskState.CANCEL_REQUESTED,
        TransitionEvent.INTERRUPT: TaskState.INTERRUPTED,
    },
    TaskState.CANCEL_REQUESTED: {
        TransitionEvent.CONFIRM_CANCEL: TaskState.CANCELLED,
        TransitionEvent.INTERRUPT: TaskState.INTERRUPTED,
    },
}

TERMINAL_STATES = frozenset(TaskState).difference(_TRANSITIONS)


def transition(state: TaskState, event: TransitionEvent) -> TaskState:
    """Return the next state for a valid event."""
    if not isinstance(state, TaskState) or not isinstance(event, TransitionEvent):
        raise InvalidTransitionError("Expected a TaskState and a TransitionEvent.")
    try:
        return _TRANSITIONS[state][event]
    except KeyError:
        raise InvalidTransitionError(
            f"Event {event.value} is unavailable from {state.value}."
        ) from None
