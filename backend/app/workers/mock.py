"""Deterministic worker for local development and fixtures."""

import asyncio
from enum import StrEnum
from math import isfinite
from uuid import UUID

from app.workers.base import (
    EventSink,
    ResultStatus,
    WorkerHealth,
    WorkerRequest,
    WorkerResult,
)


class MockOutcome(StrEnum):
    SUCCESS = "success"
    ERROR = "error"
    TIMEOUT = "timeout"


class MockWorker:
    name = "mock"
    is_mock = True

    def __init__(
        self, *, outcome: MockOutcome = MockOutcome.SUCCESS, step_delay: float = 0.05
    ) -> None:
        if not isfinite(step_delay) or step_delay < 0:
            raise ValueError("Mock step delay must be finite and nonnegative.")
        self._outcome = outcome
        self._step_delay = step_delay
        self._jobs: dict[UUID, asyncio.Event] = {}

    async def health(self) -> WorkerHealth:
        return WorkerHealth.AVAILABLE

    async def run(self, request: WorkerRequest, emit: EventSink) -> WorkerResult:
        if request.task_id in self._jobs:
            raise RuntimeError("A mock job is already running for this task.")
        cancelled = asyncio.Event()
        self._jobs[request.task_id] = cancelled
        try:
            for progress in (25, 50, 75):
                try:
                    await asyncio.wait_for(cancelled.wait(), timeout=self._step_delay)
                except TimeoutError:
                    pass
                if cancelled.is_set():
                    return WorkerResult(
                        ResultStatus.CANCELLED, "Simulated job cancelled.", mock=True
                    )
                await emit(progress)
            if self._outcome is MockOutcome.TIMEOUT:
                await cancelled.wait()
            if cancelled.is_set():
                return WorkerResult(
                    ResultStatus.CANCELLED, "Simulated job cancelled.", mock=True
                )
            if self._outcome is MockOutcome.ERROR:
                return WorkerResult(
                    ResultStatus.FAILED,
                    "Simulated worker failure.",
                    mock=True,
                    error_code="mock_error",
                )
            await emit(100)
            return WorkerResult(
                ResultStatus.SUCCEEDED, "Simulated job completed.", mock=True
            )
        finally:
            del self._jobs[request.task_id]

    async def cancel(self, task_id: UUID) -> None:
        if (job := self._jobs.get(task_id)) is not None:
            job.set()
