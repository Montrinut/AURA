from itertools import product
from typing import cast

import pytest

from app.execution.state_machine import (
    TERMINAL_STATES,
    InvalidTransitionError,
    TaskState,
    TransitionEvent,
    transition,
)

TERMINAL_CONTRACT = {
    TaskState.SUCCEEDED,
    TaskState.FAILED,
    TaskState.TIMED_OUT,
    TaskState.DENIED,
    TaskState.EXPIRED,
    TaskState.CANCELLED,
    TaskState.INTERRUPTED,
}
CANCELLABLE_STATES = {
    TaskState.QUEUED,
    TaskState.PLANNING,
    TaskState.WAITING_APPROVAL,
    TaskState.READY,
    TaskState.RUNNING,
    TaskState.VERIFYING,
}
EXPECTED_TRANSITIONS = {
    (TaskState.QUEUED, TransitionEvent.START_PLANNING): TaskState.PLANNING,
    (TaskState.PLANNING, TransitionEvent.REQUIRE_APPROVAL): TaskState.WAITING_APPROVAL,
    (TaskState.PLANNING, TransitionEvent.PLAN_READY): TaskState.READY,
    (TaskState.WAITING_APPROVAL, TransitionEvent.APPROVE): TaskState.READY,
    (TaskState.WAITING_APPROVAL, TransitionEvent.DENY): TaskState.DENIED,
    (TaskState.WAITING_APPROVAL, TransitionEvent.EXPIRE_APPROVAL): TaskState.EXPIRED,
    (TaskState.READY, TransitionEvent.START_RUNNING): TaskState.RUNNING,
    (TaskState.RUNNING, TransitionEvent.START_VERIFYING): TaskState.VERIFYING,
    (TaskState.RUNNING, TransitionEvent.FAIL): TaskState.FAILED,
    (TaskState.RUNNING, TransitionEvent.TIME_OUT): TaskState.TIMED_OUT,
    (TaskState.VERIFYING, TransitionEvent.SUCCEED): TaskState.SUCCEEDED,
    (TaskState.VERIFYING, TransitionEvent.FAIL): TaskState.FAILED,
    (TaskState.VERIFYING, TransitionEvent.TIME_OUT): TaskState.TIMED_OUT,
    (TaskState.CANCEL_REQUESTED, TransitionEvent.CONFIRM_CANCEL): TaskState.CANCELLED,
}
EXPECTED_TRANSITIONS.update(
    ((state, TransitionEvent.REQUEST_CANCEL), TaskState.CANCEL_REQUESTED)
    for state in CANCELLABLE_STATES
)
EXPECTED_TRANSITIONS.update(
    ((state, TransitionEvent.INTERRUPT), TaskState.INTERRUPTED)
    for state in CANCELLABLE_STATES | {TaskState.CANCEL_REQUESTED}
)


@pytest.mark.parametrize(("state", "event"), tuple(product(TaskState, TransitionEvent)))
def test_transition_matrix(state: TaskState, event: TransitionEvent) -> None:
    expected = EXPECTED_TRANSITIONS.get((state, event))
    if expected is None:
        with pytest.raises(InvalidTransitionError):
            transition(state, event)
    else:
        assert transition(state, event) is expected


def test_terminal_states_match_lifecycle() -> None:
    assert TERMINAL_STATES == TERMINAL_CONTRACT


@pytest.mark.parametrize(
    ("state", "event"),
    [("QUEUED", TransitionEvent.START_PLANNING), (TaskState.QUEUED, "start_planning")],
)
def test_rejects_unvalidated_strings(state: object, event: object) -> None:
    with pytest.raises(InvalidTransitionError):
        transition(cast(TaskState, state), cast(TransitionEvent, event))
