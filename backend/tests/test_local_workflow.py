from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.db.engine import create_sqlite_engine
from app.db.models import Base, TaskStep
from app.execution.queue import TaskQueue, WorkerPool
from app.execution.state_machine import TaskState, TransitionEvent
from app.projects import register_project
from app.schemas.plan import PlanTool
from app.security.approvals import ApprovalService
from app.tools import registry
from app.tools.downloads_controls import DownloadsControls
from app.tools.registry import ToolDeniedError, ToolRegistry
from app.tools.system_status import SystemStatus
from app.workers.base import ResultStatus, WorkerRequest
from app.workers.local_tools import LOCAL_TOOL_WORKER, LocalToolWorker


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "case", ["success", "unverified", "denied", "cancel", "restart", "cycle", "unknown", "timeout"]
)
async def test_local_workflow_fences_downstream_steps(tmp_path, monkeypatch, case):
    engine = create_sqlite_engine(tmp_path / "workflow.db")
    Base.metadata.create_all(engine)
    queue = TaskQueue(engine)
    root = tmp_path / "project"
    root.mkdir()
    try:
        with Session(engine) as session, session.begin():
            project = register_project(session, name="Workflow fixture", allowed_root=root)
            project_id = project.id
        task = queue.enqueue(
            goal="Evaluate local fixture", idempotency_key=str(uuid4()),
            requested_worker=LOCAL_TOOL_WORKER, project_id=project_id,
        )
        order = (PlanTool.SYSTEM_STATUS, PlanTool.DOWNLOADS_CONTROLS, PlanTool.LIST_PROJECT_FILES)
        with Session(engine) as session, session.begin():
            session.add_all(TaskStep(
                task_id=task.id, ordinal=index,
                tool="unknown" if case == "unknown" and index == 2 else tool, worker="local",
                state=TaskState.QUEUED, instruction=tool,
                depends_on=([2] if case == "cycle" else [index - 1] if index else []),
            ) for index, tool in enumerate(order))
        queue.advance(task.id, TransitionEvent.START_PLANNING)
        queue.advance(task.id, TransitionEvent.PLAN_READY)
        claimed = queue.claim(task.id, WorkerPool.LOCAL)
        assert claimed is not None and claimed.lease_id is not None
        request = WorkerRequest(task.id, task.goal, 10, lease_id=claimed.lease_id)
        called = []
        clock = 0.0

        def metrics():
            nonlocal clock
            called.append("metrics")
            if case == "timeout":
                clock = 10.0
            return SystemStatus(5, 1024, 512, None)

        def controls():
            called.append("controls")
            if case == "denied":
                raise ToolDeniedError("Fixture policy denial.")
            if case == "cancel":
                queue.request_cancel(task.id)
            if case == "restart":
                assert queue.recover_interrupted() == (task.id,)
            return DownloadsControls("not_found" if case == "unverified" else "ok")

        actual_list = registry.list_project_files

        def list_files(*args, **kwargs):
            called.append("files")
            return actual_list(*args, **kwargs)

        async def emit(_percent):
            pass

        monkeypatch.setattr(registry, "get_system_status", metrics)
        monkeypatch.setattr(registry, "read_downloads_controls", controls)
        monkeypatch.setattr(registry, "list_project_files", list_files)
        monkeypatch.setattr("app.workers.local_tools.monotonic", lambda: clock)
        worker = LocalToolWorker(engine, ToolRegistry(engine, ApprovalService(engine)))
        result = await worker.run(request, emit)
        steps = queue.workflow_steps(task.id)
        states = [step.state for step, _ in steps]
        events, _ = queue.event_batch(task.id, after_id=0, limit=100)
        evidence = [e.payload_json["evidence"] for e in events if e.type == "workflow.step"]
        if case == "success":
            assert called == ["metrics", "controls", "files"]
            assert result.status == ResultStatus.SUCCEEDED
            assert states == [TaskState.SUCCEEDED] * 3
            assert sum(row.get("verified") is True for row in evidence) == 3
        elif case in {"cycle", "unknown"}:
            assert not called and not evidence and states == [TaskState.QUEUED] * 3
            assert result.error_code == "invalid_dependency"
        elif case == "timeout":
            assert called == ["metrics"]
            assert states == [TaskState.SUCCEEDED, TaskState.QUEUED, TaskState.QUEUED]
            assert result.status == ResultStatus.TIMED_OUT
        else:
            assert called == ["metrics", "controls"]
            assert result.status == ResultStatus.FAILED
            assert states[0] == TaskState.SUCCEEDED and not steps[2][1]
            assert states[2] == (TaskState.INTERRUPTED if case == "restart" else TaskState.QUEUED)
            if case in {"unverified", "denied"}:
                assert states[1] == TaskState.FAILED and evidence[-1]["verified"] is False
            if case == "restart":
                assert queue.get(task.id).state == TaskState.INTERRUPTED
                assert queue.claim(task.id, WorkerPool.LOCAL) is None
                await worker.run(request, emit)
                assert called == ["metrics", "controls"]
            if case == "cancel":
                assert queue.get(task.id).state == TaskState.CANCEL_REQUESTED
    finally:
        engine.dispose()
