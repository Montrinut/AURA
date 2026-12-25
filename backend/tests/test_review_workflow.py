import asyncio
import json
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.orchestrator import enqueue_review_workflow, remember_project_fact
from app.db.engine import create_sqlite_engine
from app.db.models import Base, Project, Task, TaskStep
from app.execution.dispatcher import Dispatcher
from app.execution.queue import LeaseLostError, TaskQueue, WorkerPool
from app.execution.state_machine import TaskState
from app.schemas.plan import Plan
from app.workers.base import ResultStatus, WorkerRequest, WorkerResult
from app.workers.mock import MockWorker
from app.workers.review import (
    MAX_HANDOFF_BYTES,
    MAX_SUMMARY_BYTES,
    REVIEW_WORKER,
    ReviewWorkflowWorker,
)


class ReviewFixture(MockWorker):
    def __init__(self, name, calls, result, *, pause=None):
        super().__init__()
        self.name = name
        self.calls = calls
        self.result = result
        self.pause = pause

    async def run(self, request, emit):
        assert len(request.prompt.encode("utf-8")) <= MAX_HANDOFF_BYTES
        self.calls.append((self.name, json.loads(request.prompt)))
        if self.pause is not None:
            await self.pause.wait()
        return self.result

    async def cancel(self, task_id):
        if self.pause is not None:
            self.pause.set()


@pytest.fixture
def store(tmp_path: Path):
    engine = create_sqlite_engine(tmp_path / "review.db")
    Base.metadata.create_all(engine)
    with Session(engine) as session, session.begin():
        first = Project(name="Target", allowed_root=str(tmp_path / "one"))
        second = Project(name="Other", allowed_root=str(tmp_path / "two"))
        session.add_all([first, second])
        session.flush()
        projects = (first.id, second.id)
    try:
        yield engine, *projects
    finally:
        engine.dispose()


def review_plan(project_id: UUID, *, followup: bool = False) -> Plan:
    def step(step_id, worker, instruction, depends_on):
        return {
            "id": step_id,
            "worker_hint": worker,
            "tool": "worker.review",
            "project_id": str(project_id),
            "instruction": instruction,
            "depends_on": depends_on,
        }

    steps = [
        step("verify", "codex", "Review the proposed finding.", ["draft"]),
        step("draft", "claude", "Draft a read-only finding.", []),
    ]
    if followup:
        steps.append(step("confirm", "claude", "Confirm the verification.", ["verify"]))
    return Plan.model_validate(
        {"intent": "code_review", "requires_clarification": False, "steps": steps}
    )


def submit(engine, project_id, *, fact_names=(), followup=False):
    return enqueue_review_workflow(
        engine,
        project_id=project_id,
        goal="Review the synthetic project",
        plan=review_plan(project_id, followup=followup),
        idempotency_key="fixture-review",
        fact_names=fact_names,
    )


def rows(engine, task_id):
    with Session(engine) as session:
        return list(
            session.scalars(
                select(TaskStep)
                .where(TaskStep.task_id == task_id)
                .order_by(TaskStep.ordinal)
            )
        )


async def wait_for_state(queue, task_id, expected):
    async with asyncio.timeout(5):
        while (await asyncio.to_thread(queue.get, task_id)).state != expected:
            await asyncio.sleep(0.01)


def test_claude_to_codex_replays_persisted_bounded_direct_handoffs(store):
    engine, project, other_project = store
    remember_project_fact(engine, project, "language", "Python")
    remember_project_fact(engine, project, "unselected", "outside the selected scope")
    remember_project_fact(engine, other_project, "language", "Other project")
    task_id = submit(engine, project, fact_names=("language",), followup=True)
    remember_project_fact(engine, project, "language", "changed after submission")
    assert submit(engine, project, fact_names=("language",), followup=True) == task_id
    queue = TaskQueue(engine)
    assert queue.get(task_id).state == TaskState.READY
    calls = []
    draft_text = "finding ✅" * 160
    claude = ReviewFixture(
        "claude",
        calls,
        WorkerResult(
            ResultStatus.SUCCEEDED,
            draft_text,
            True,
            details={"untrusted_extra": "omit"},
        ),
    )

    class CodexFixture(ReviewFixture):
        async def run(self, request, emit):
            stored = await asyncio.to_thread(rows, engine, request.task_id)
            assert stored[0].state == TaskState.SUCCEEDED
            assert (
                stored[0].handoff_summary
                == json.loads(request.prompt)["dependency_summaries"][0]["summary"]
            )
            return await super().run(request, emit)

    codex = CodexFixture(
        "codex", calls, WorkerResult(ResultStatus.SUCCEEDED, "Verified.", True)
    )
    worker = ReviewWorkflowWorker(engine, {"claude": claude, "codex": codex})

    async def scenario():
        stop = asyncio.Event()
        dispatch = Dispatcher(
            queue, MockWorker(), review_workflow=worker, poll_interval=0.01
        )
        running = asyncio.create_task(dispatch.run(stop))
        try:
            await wait_for_state(queue, task_id, TaskState.SUCCEEDED)
        finally:
            stop.set()
            await running

    asyncio.run(scenario())
    assert [name for name, _ in calls] == ["claude", "codex", "claude"]
    assert all(call["project_facts"] == {"language": "Python"} for _, call in calls)
    assert calls[0][1]["dependency_summaries"] == []
    predecessor = calls[1][1]["dependency_summaries"][0]
    assert predecessor["worker"] == "claude" and predecessor["ordinal"] == 0
    assert len(predecessor["summary"].encode("utf-8")) <= MAX_SUMMARY_BYTES
    assert "untrusted_extra" not in str(calls)
    assert calls[2][1]["dependency_summaries"] == [
        {"ordinal": 1, "worker": "codex", "summary": "Verified."}
    ]
    assert all(
        step.state == TaskState.SUCCEEDED and step.attempts == 1
        for step in rows(engine, task_id)
    )
    _, result = queue.detail(task_id)
    assert result is not None and result["mock"] is True


@pytest.mark.parametrize("failure", ["failed", "cancel", "recover"])
def test_incomplete_predecessor_blocks_the_dependent_worker(store, failure):
    engine, project, _ = store
    task_id = submit(engine, project)
    queue = TaskQueue(engine)
    calls = []

    async def scenario():
        stop = asyncio.Event()
        paused = asyncio.Event() if failure != "failed" else None
        claude = ReviewFixture(
            "claude",
            calls,
            WorkerResult(
                ResultStatus.FAILED if failure == "failed" else ResultStatus.SUCCEEDED,
                "Fixture result.",
                True,
            ),
            pause=paused,
        )
        codex = ReviewFixture(
            "codex", calls, WorkerResult(ResultStatus.SUCCEEDED, "Verified.", True)
        )
        worker = ReviewWorkflowWorker(engine, {"claude": claude, "codex": codex})
        dispatch = Dispatcher(
            queue, MockWorker(), review_workflow=worker, poll_interval=0.01
        )
        running = asyncio.create_task(dispatch.run(stop))
        expected = {
            "failed": TaskState.FAILED,
            "cancel": TaskState.CANCELLED,
            "recover": TaskState.INTERRUPTED,
        }
        try:
            if paused is not None:
                async with asyncio.timeout(5):
                    while not calls:
                        await asyncio.sleep(0.01)
                if failure == "cancel":
                    await dispatch.cancel(task_id)
                else:
                    await asyncio.to_thread(queue.recover_interrupted)
                    paused.set()
            await wait_for_state(queue, task_id, expected[failure])
        finally:
            stop.set()
            await running
        return expected[failure]

    expected = asyncio.run(scenario())
    assert [name for name, _ in calls] == ["claude"]
    steps = rows(engine, task_id)
    assert [step.attempts for step in steps] == [1, 0]
    assert all(
        step.state == expected and step.handoff_summary is None for step in steps
    )


def test_trusted_submission_rejects_conflicts_and_other_project_facts(store):
    engine, project, other_project = store
    remember_project_fact(engine, other_project, "private", "project-scoped")
    with pytest.raises(ValueError, match="selected review fact"):
        submit(engine, project, fact_names=("private",))
    task_id = submit(engine, project)
    with pytest.raises(ValueError, match="idempotency key"):
        submit(engine, project, followup=True)
    assert len(rows(engine, task_id)) == 2


@pytest.mark.parametrize("change", ["snapshot", "project"])
def test_scope_change_during_review_prevents_commit_and_handoff(store, change):
    engine, project, _ = store
    remember_project_fact(engine, project, "language", "Python")
    task_id = submit(engine, project, fact_names=("language",))
    queue = TaskQueue(engine)
    calls = []
    result = WorkerResult(ResultStatus.SUCCEEDED, "Tentative result.", True)

    def alter_scope():
        with Session(engine) as session, session.begin():
            if change == "snapshot":
                session.get_one(Task, task_id).review_facts = {"language": "changed"}
            else:
                session.get_one(Project, project).active = False

    class ScopeChangeFixture(ReviewFixture):
        async def run(self, request, emit):
            outcome = await super().run(request, emit)
            await asyncio.to_thread(alter_scope)
            return outcome

    async def scenario():
        workflow = ReviewWorkflowWorker(
            engine,
            {
                "claude": ScopeChangeFixture("claude", calls, result),
                "codex": ReviewFixture("codex", calls, result),
            },
        )
        stop = asyncio.Event()
        running = asyncio.create_task(
            Dispatcher(
                queue, MockWorker(), review_workflow=workflow, poll_interval=0.01
            ).run(stop)
        )
        try:
            await wait_for_state(queue, task_id, TaskState.FAILED)
        finally:
            stop.set()
            await running

    asyncio.run(scenario())
    assert [name for name, _ in calls] == ["claude"]
    assert all(step.handoff_summary is None for step in rows(engine, task_id))


def test_stale_lease_and_unregistered_dispatch_do_not_run_review_steps(store):
    engine, project, _ = store
    task_id = submit(engine, project)
    queue = TaskQueue(engine)
    assert queue.ready_tasks(limit=1, requested_workers=("auto", "mock")) == []
    leased = queue.claim(task_id, WorkerPool.LOCAL)
    assert leased is not None and leased.lease_id is not None
    queue.recover_interrupted()
    calls = []
    result = WorkerResult(ResultStatus.SUCCEEDED, "Unchecked", True)
    worker = ReviewWorkflowWorker(
        engine,
        {name: ReviewFixture(name, calls, result) for name in ("claude", "codex")},
    )
    request = WorkerRequest(task_id, "Fixture goal", 5, lease_id=leased.lease_id)

    async def progress(percent):
        pytest.fail(f"Unexpected progress {percent}")

    with pytest.raises(LeaseLostError):
        asyncio.run(worker.run(request, progress))
    assert not calls
    with Session(engine) as session:
        assert session.get_one(Task, task_id).requested_worker == REVIEW_WORKER
    assert all(
        step.attempts == 0 and step.state == TaskState.INTERRUPTED
        for step in rows(engine, task_id)
    )
