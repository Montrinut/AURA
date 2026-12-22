"""Contract between the dispatcher and a task worker."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol
from uuid import UUID

type EventSink = Callable[[int], Awaitable[None]]
type ResultPayload = dict[str, object]


class WorkerHealth(StrEnum):
    AVAILABLE = "available"
    AUTH_REQUIRED = "auth_required"
    RATE_LIMITED = "rate_limited"
    UNAVAILABLE = "unavailable"
    DISABLED = "disabled"
    UNKNOWN = "unknown"


class ResultStatus(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    TIMED_OUT = "timed_out"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class WorkerRequest:
    task_id: UUID
    prompt: str
    timeout_seconds: float
    lease_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class WorkerResult:
    status: ResultStatus
    summary: str
    mock: bool
    error_code: str | None = None
    details: dict[str, object] | None = None

    def payload(self) -> ResultPayload:
        payload: ResultPayload = {
            "status": self.status.value,
            "summary": self.summary,
            "mock": self.mock,
            "error_code": self.error_code,
        }
        if self.details is not None:
            payload["details"] = self.details
        return payload


class Worker(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def is_mock(self) -> bool: ...

    async def health(self) -> WorkerHealth: ...
    async def run(self, request: WorkerRequest, emit: EventSink) -> WorkerResult: ...
    async def cancel(self, task_id: UUID) -> None: ...
