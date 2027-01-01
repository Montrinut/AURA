"""Dispatch ready tasks to the configured local workers in the backend process."""

import asyncio
from collections.abc import Sequence
from contextlib import suppress
from datetime import UTC, datetime
from math import isfinite
from uuid import UUID

from app.db.models import Task
from app.execution.coding_workflow import CodingWorkflows
from app.execution.queue import LeaseLostError, TaskQueue, WorkerPool
from app.execution.state_machine import TaskState, TransitionEvent
from app.security.approvals import APPROVAL_MOCK_WORKER
from app.security.policy import (
    CHECKPOINT_WORKER,
    CLOUD_WORKERS,
    EXPLORER_WORKER,
    TERMINAL_WORKER,
    WORKFLOW_WORKER,
)
from app.workers.base import ResultStatus, Worker, WorkerRequest, WorkerResult
from app.workers.explorer import ExplorerWorker
from app.workers.local_tools import LOCAL_TOOL_WORKER, LocalToolWorker
from app.workers.review import REVIEW_WORKER, ReviewWorkflowWorker
from app.workers.terminal import ProjectTerminalWorker
from app.workers.workflow import VerifiedWorkflowWorker

_RESULT_EVENT = {
    ResultStatus.SUCCEEDED: TransitionEvent.SUCCEED,
    ResultStatus.FAILED: TransitionEvent.FAIL,
    ResultStatus.TIMED_OUT: TransitionEvent.TIME_OUT,
    ResultStatus.CANCELLED: TransitionEvent.CONFIRM_CANCEL,
}


class Dispatcher:
    def __init__(
        self,
        queue: TaskQueue,
        worker: Worker,
        *,
        local_tools: LocalToolWorker | None = None,
        review_workflow: ReviewWorkflowWorker | None = None,
        project_terminal: ProjectTerminalWorker | None = None,
        checkpoint: Worker | None = None,
        coding_workflows: CodingWorkflows | None = None,
        cloud_workers: Sequence[Worker] = (),
        explorer: ExplorerWorker | None = None,
        workflow: VerifiedWorkflowWorker | None = None,
        poll_interval: float = 0.1,
        default_timeout: float = 30.0,
    ) -> None:
        if not all(
            isfinite(value) and value > 0 for value in (poll_interval, default_timeout)
        ):
            raise ValueError("Dispatcher intervals must be positive and finite.")
        if not worker.is_mock:
            raise ValueError("This dispatcher accepts mock workers only.")
        self._queue = queue
        self._coding_workflows = coding_workflows
        self._workers: dict[str, Worker] = dict.fromkeys(
            ("auto", worker.name, APPROVAL_MOCK_WORKER), worker
        )
        if local_tools is not None:
            self._workers[LOCAL_TOOL_WORKER] = local_tools
        if review_workflow is not None:
            self._workers[REVIEW_WORKER] = review_workflow
        if project_terminal is not None:
            self._workers[TERMINAL_WORKER] = project_terminal
        if checkpoint is not None:
            self._workers[CHECKPOINT_WORKER] = checkpoint
        if explorer is not None:
            self._workers[EXPLORER_WORKER] = explorer
        if workflow is not None:
            self._workers[WORKFLOW_WORKER] = workflow
        for cloud_worker in cloud_workers:
            if (
                cloud_worker.name not in CLOUD_WORKERS
                or cloud_worker.name in self._workers
            ):
                raise ValueError("The dispatcher requires distinct, known cloud adapters.")
            self._workers[cloud_worker.name] = cloud_worker
        self._worker_names = tuple(self._workers)
        self._poll_interval = poll_interval
        self._default_timeout = default_timeout

    async def run(self, stop: asyncio.Event) -> None:
        """Poll and execute one leased job at a time until stopped."""
        await asyncio.to_thread(self._queue.expire_leases)
        while not stop.is_set():
            ready = await asyncio.to_thread(
                self._queue.ready_tasks,
                limit=1,
                requested_workers=self._worker_names,
            )
            if ready and not stop.is_set():
                pool = (
                    WorkerPool.CLOUD
                    if ready[0].requested_worker in CLOUD_WORKERS
                    else WorkerPool.LOCAL
                )
                task = await asyncio.to_thread(
                    self._queue.claim, ready[0].id, pool
                )
                if task is not None:
                    worker = self._workers.get(task.requested_worker)
                    if worker is not None:
                        await self._execute(task, stop, worker)
                    continue
            with suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=self._poll_interval)

    async def cancel(self, task_id: UUID) -> Task:
        """Record cancellation with the queue and return the resulting state."""
        return await asyncio.to_thread(self._queue.request_cancel, task_id)

    async def _execute(self, task: Task, stop: asyncio.Event, worker: Worker) -> None:
        lease_id = task.lease_id
        if lease_id is None:
            raise LeaseLostError("A dispatcher job requires a lease.")

        timeout = self._default_timeout
        if task.deadline is not None:
            timeout = min(timeout, (task.deadline - datetime.now(UTC)).total_seconds())

        cancelled = WorkerResult(
            ResultStatus.CANCELLED, "Worker job cancelled.", mock=worker.is_mock
        )
        timed_out = WorkerResult(
            ResultStatus.TIMED_OUT,
            "Worker job timed out.",
            mock=worker.is_mock,
            error_code="timeout",
        )

        async def emit(percent: int) -> None:
            await asyncio.to_thread(
                self._queue.record_progress,
                task.id,
                lease_id,
                percent,
                mock=worker.is_mock,
            )

        try:
            if stop.is_set():
                await asyncio.to_thread(self._queue.interrupt, task.id, lease_id)
                return
            if timeout <= 0:
                result: WorkerResult | None = timed_out
            else:
                request = WorkerRequest(task.id, task.goal, timeout, lease_id=lease_id)
                running = asyncio.create_task(worker.run(request, emit))
                try:
                    result = await self._supervise(
                        request, lease_id, running, stop, cancelled, timed_out, worker
                    )
                finally:
                    await self._stop_worker(task.id, running, worker)

            if result is None:
                await asyncio.to_thread(self._queue.interrupt, task.id, lease_id)
            else:
                await asyncio.to_thread(
                    self._queue.finish,
                    task.id,
                    lease_id,
                    _RESULT_EVENT[result.status],
                    result=result.payload(),
                    cancelled_result=cancelled.payload(),
                    on_success=self._coding_workflows.on_success if self._coding_workflows else None,
                )
        except LeaseLostError:
            # Release expired leases only after the previous job has stopped.
            await asyncio.to_thread(self._queue.expire_leases)

    async def _supervise(
        self,
        request: WorkerRequest,
        lease_id: UUID,
        running: asyncio.Task[WorkerResult],
        stop: asyncio.Event,
        cancelled: WorkerResult,
        timed_out: WorkerResult,
        worker: Worker,
    ) -> WorkerResult | None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + request.timeout_seconds
        renewal_interval = self._queue.lease_duration.total_seconds() / 2
        renew_at = loop.time() + renewal_interval
        while True:
            task = await asyncio.to_thread(self._queue.get, request.task_id)
            if task.lease_id != lease_id:
                raise LeaseLostError("The dispatcher no longer owns the task lease.")
            if task.state == TaskState.CANCEL_REQUESTED or running.cancelled():
                return cancelled
            if stop.is_set():
                return None
            now = loop.time()
            if now >= deadline:
                return timed_out
            if running.done():
                try:
                    return running.result()
                except Exception:
                    return WorkerResult(
                        ResultStatus.FAILED,
                        "Worker job failed.",
                        mock=worker.is_mock,
                        error_code="worker_error",
                    )
            if now >= renew_at:
                await asyncio.to_thread(self._queue.renew, request.task_id, lease_id)
                renew_at = loop.time() + renewal_interval
                now = loop.time()
            await asyncio.wait(
                (running,),
                timeout=max(
                    0.0, min(self._poll_interval, deadline - now, renew_at - now)
                ),
            )

    async def _stop_worker(
        self, task_id: UUID, running: asyncio.Task[WorkerResult], worker: Worker
    ) -> None:
        try:
            if not running.done():
                await worker.cancel(task_id)
        finally:
            if not running.done():
                running.cancel()
            await asyncio.gather(running, return_exceptions=True)
