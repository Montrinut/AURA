import os
import subprocess
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.db.engine import create_sqlite_engine
from app.db.models import AuditLog, Base, Project
from app.execution.queue import TaskQueue, WorkerPool
from app.execution.state_machine import TransitionEvent
from app.projects import register_project
from app.schemas.plan import PlanTool
from app.security.approvals import ApprovalService
from app.tools import project_files, registry, system_status
from app.tools.project_files import ProjectEntry, ProjectFiles
from app.tools.registry import ToolDeniedError, ToolNotRegisteredError, ToolRegistry
from app.tools.system_status import NvidiaGpuStatus, SystemStatus


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    database = create_sqlite_engine(tmp_path / "tools.db")
    Base.metadata.create_all(database)
    try:
        yield database
    finally:
        database.dispose()


@pytest.fixture
def tools(engine: Engine) -> ToolRegistry:
    return ToolRegistry(engine, ApprovalService(engine))


def running_task(
    engine: Engine, *, project_id: UUID | None = None
) -> tuple[UUID, UUID]:
    queue = TaskQueue(engine)
    task = queue.enqueue(
        goal="Tool fixture", idempotency_key=str(uuid4()), project_id=project_id
    )
    queue.advance(task.id, TransitionEvent.START_PLANNING)
    queue.advance(task.id, TransitionEvent.PLAN_READY)
    claimed = queue.claim(task.id, WorkerPool.LOCAL)
    assert claimed is not None and claimed.lease_id is not None
    return claimed.id, claimed.lease_id


def test_unregistered_tools_and_invalid_leases_never_invoke_handlers(
    engine: Engine, tools: ToolRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    def never_sample() -> SystemStatus:
        pytest.fail("A denied request reached the telemetry handler.")

    monkeypatch.setattr(registry, "get_system_status", never_sample)
    task_id, lease_id = running_task(engine)
    assert tools.tools == {
        PlanTool.SYSTEM_STATUS,
        PlanTool.LIST_PROJECT_FILES,
        PlanTool.DOWNLOADS_CONTROLS,
    }
    for tool in ("shell", "worker.review"):
        with pytest.raises(ToolNotRegisteredError):
            tools.run(tool, task_id=task_id, lease_id=lease_id)
    with pytest.raises(ToolDeniedError):
        tools.run("get_system_status", task_id=task_id, lease_id=uuid4())
    with pytest.raises(ToolDeniedError):
        tools.run(
            "get_system_status", task_id=task_id, lease_id=lease_id, relative_path="src"
        )
    with pytest.raises(ToolDeniedError):
        tools.run("list_project_files", task_id=task_id, lease_id=lease_id)

    with Session(engine) as session:
        records = session.scalars(select(AuditLog)).all()
        assert len(records) == 3 and all(record.outcome == "deny" for record in records)


def test_authorized_system_status_reads_psutil_and_fixed_nvidia_query(
    engine: Engine, tools: ToolRegistry, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    executable = tmp_path / "nvidia-smi.exe"
    calls = []

    def query(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(
            argv, 0, "0,17,4096,1024\n1,[N/A],8192,[N/A]\n", ""
        )

    monkeypatch.setattr(system_status, "_nvidia_smi", lambda: executable)
    monkeypatch.setattr(system_status, "_read_battery", lambda: None)
    monkeypatch.setenv("SystemRoot", r"C:\Windows")
    monkeypatch.setenv("ProgramFiles", r"C:\Program Files")
    monkeypatch.setattr(system_status.subprocess, "run", query)
    monkeypatch.setattr(system_status.psutil, "cpu_percent", lambda *, interval: 25.0)
    monkeypatch.setattr(
        system_status.psutil,
        "virtual_memory",
        lambda: SimpleNamespace(total=1600, available=800),
    )
    task_id, lease_id = running_task(engine)
    result = tools.run("get_system_status", task_id=task_id, lease_id=lease_id)
    assert result == SystemStatus(
        25.0,
        1600,
        800,
        (NvidiaGpuStatus(0, 17, 4096, 1024), NvidiaGpuStatus(1, None, 8192, None)),
    )
    assert len(calls) == 1
    argv, options = calls[0]
    assert argv == [
        str(executable),
        "--query-gpu=index,utilization.gpu,memory.total,memory.used",
        "--format=csv,noheader,nounits",
    ]
    assert options["shell"] is False and options["cwd"] == executable.parent
    assert set(options["env"]) == {"SystemRoot", "ProgramFiles"}
    assert options["timeout"] == 3.0
    with Session(engine) as session:
        record = session.scalars(select(AuditLog)).one()
        assert (record.task_id, record.action, record.outcome) == (
            task_id,
            "policy.authorize",
            "allow",
        )


@pytest.mark.parametrize("failure", ["missing", "timeout", "driver", "malformed"])
def test_unavailable_nvidia_metrics_do_not_hide_cpu_or_ram(
    failure: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    executable = None if failure == "missing" else tmp_path / "nvidia-smi.exe"

    def query(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        if failure == "timeout":
            raise subprocess.TimeoutExpired(argv, 3.0)
        if failure == "driver":
            raise subprocess.CalledProcessError(1, argv)
        if failure == "missing":
            pytest.fail("The missing NVIDIA binary was invoked.")
        return subprocess.CompletedProcess(argv, 0, "invalid payload\n", "")

    monkeypatch.setattr(system_status, "_nvidia_smi", lambda: executable)
    monkeypatch.setattr(system_status.subprocess, "run", query)
    status = system_status.get_system_status()
    assert 0 <= status.cpu_percent <= 100
    assert 0 <= status.ram_available_bytes <= status.ram_total_bytes
    assert status.ram_total_bytes > 0 and status.nvidia_gpus is None


def test_nvidia_probe_uses_driver_directories_instead_of_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    windows = tmp_path / "Windows"
    legacy = tmp_path / "Program Files" / "NVIDIA Corporation" / "NVSMI"
    legacy.mkdir(parents=True)
    (tmp_path / "nvidia-smi.exe").touch()
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("SystemRoot", str(windows))
    monkeypatch.setenv("ProgramFiles", str(legacy.parents[1]))
    assert system_status._nvidia_smi() is None
    executable = legacy / "nvidia-smi.exe"
    executable.touch()
    assert system_status._nvidia_smi() == executable


def test_listing_omits_secret_and_hardlink_entries_and_does_not_recurse(
    engine: Engine, tools: ToolRegistry, tmp_path: Path
) -> None:
    root = tmp_path / "project"
    source = root / "src"
    source.mkdir(parents=True)
    (root / "README.md").touch()
    (root / ".env").touch()
    (root / ".ssh").mkdir()
    (root / "example.pem").touch()
    (source / "main.py").touch()
    (source / ".env.local").touch()
    outside = tmp_path / "outside.txt"
    outside.touch()
    os.link(outside, root / "alias.txt")
    with Session(engine) as session, session.begin():
        project_id = register_project(session, name="Fixture", allowed_root=root).id
    task_id, lease_id = running_task(engine, project_id=project_id)
    scope = {"task_id": task_id, "lease_id": lease_id, "project_id": project_id}
    result = tools.run("list_project_files", **scope)
    assert result == ProjectFiles(
        (ProjectEntry("README.md", "file"), ProjectEntry("src", "directory")), False
    )
    assert tools.run(
        "list_project_files", **scope, relative_path="src"
    ) == ProjectFiles((ProjectEntry("main.py", "file"),), False)
    for path in ("../", str(tmp_path), ".ssh", "README.md", "src/.."):
        with pytest.raises(ToolDeniedError):
            tools.run("list_project_files", **scope, relative_path=path)


def test_listing_rejects_wrong_or_inactive_projects_and_bounds_entries(
    engine: Engine, tools: ToolRegistry, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = tmp_path / "project"
    other = tmp_path / "other"
    root.mkdir()
    other.mkdir()
    for name in ("a.txt", "b.txt", "c.txt"):
        (root / name).touch()
    with Session(engine) as session, session.begin():
        project_id = register_project(session, name="Fixture", allowed_root=root).id
        other_id = register_project(session, name="Other", allowed_root=other).id
    task_id, lease_id = running_task(engine, project_id=project_id)
    monkeypatch.setattr(project_files, "_MAX_ENTRIES", 2)

    result = tools.run(
        "list_project_files", task_id=task_id, lease_id=lease_id, project_id=project_id
    )
    assert (
        isinstance(result, ProjectFiles)
        and result.truncated
        and len(result.entries) == 2
    )
    with pytest.raises(ToolDeniedError):
        tools.run(
            "list_project_files",
            task_id=task_id,
            lease_id=lease_id,
            project_id=other_id,
        )
    with Session(engine) as session, session.begin():
        project = session.get(Project, project_id)
        assert project is not None
        project.active = False
    with pytest.raises(ToolDeniedError):
        tools.run(
            "list_project_files",
            task_id=task_id,
            lease_id=lease_id,
            project_id=project_id,
        )
