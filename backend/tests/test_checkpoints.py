from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.db.engine import create_sqlite_engine, sqlite_write_session
from app.db.models import Base, ChangeCheckpoint
from app.execution import checkpoints
from app.execution.checkpoints import (
    ChangeAction,
    CheckpointConflict,
    CheckpointError,
    CheckpointRecoveryRequired,
    CheckpointService,
    CheckpointState,
)
from app.execution.queue import TaskQueue, WorkerPool
from app.execution.state_machine import TransitionEvent
from app.projects import register_project
from app.security.approvals import ApprovalService, DecisionOutcome
from app.security.paths import UnsafePathError


@pytest.fixture
def fixture(tmp_path: Path):
    project = tmp_path / "project"
    project.mkdir()
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    (project / "first.txt").write_bytes(b"old first\r\n")
    (project / "second.txt").write_bytes(b"old second")
    (project / "other.txt").write_bytes(b"keep this")
    engine = create_sqlite_engine(runtime / "fixture.db")
    Base.metadata.create_all(engine)
    with Session(engine) as session, session.begin():
        project_id = register_project(session, name="Fixture", allowed_root=project).id
    queue = TaskQueue(engine)
    approvals = ApprovalService(engine)
    service = CheckpointService(engine, approvals, runtime)
    original = queue.enqueue(
        goal="Fixture edit",
        project_id=project_id,
        idempotency_key="edit",
        prepare_mock=True,
    )
    lease = queue.claim(original.id, WorkerPool.LOCAL)
    assert lease is not None and lease.lease_id is not None
    try:
        yield (
            engine,
            project,
            project_id,
            queue,
            approvals,
            service,
            original.id,
            lease.lease_id,
        )
    finally:
        engine.dispose()


def approve(approvals, scope):
    proposal = approvals.request(scope)
    assert proposal is not None
    assert (
        approvals.decide(proposal.id, proposal.scope_hash, approve=True)
        == DecisionOutcome.APPROVED
    )
    return proposal.id


def preview(fixture, *, only_first=False):
    _, project, project_id, _, approvals, service, task, lease = fixture
    checkpoint = service.prepare(task, project_id, ("first.txt", "second.txt"))
    edit_approval = approve(
        approvals, service.scope(checkpoint, ChangeAction.EDIT, task_id=task)
    )
    with service.edit(
        checkpoint, task_id=task, lease_id=lease, approval_id=edit_approval
    ) as export:
        assert export.directory != project
        (export.directory / "first.txt").write_bytes(b"new first\r\n")
        if not only_first:
            (export.directory / "second.txt").write_bytes(b"new second")
        (export.directory / "other.txt").write_bytes(b"unscoped workspace file")
    assert not export.directory.exists()
    assert (project / "first.txt").read_bytes() == b"old first\r\n"
    assert (project / "second.txt").read_bytes() == b"old second"
    return checkpoint, edit_approval


def change(fixture, checkpoint, action):
    _, _, _, _, approvals, service, task, lease = fixture
    token = approve(approvals, service.scope(checkpoint, action, task_id=task))
    operation = service.apply if action == ChangeAction.APPLY else service.rollback
    operation(checkpoint, task_id=task, lease_id=lease, approval_id=token)
    return token


def test_preview_apply_and_rollback_bind_exact_bytes_and_separate_approvals(fixture):
    _, project, project_id, queue, approvals, service, task, lease = fixture
    checkpoint, edit_approval = preview(fixture, only_first=True)
    diff = service.preview(checkpoint)
    assert diff.files == ("first.txt",)
    assert "-old first\r\n" in diff.diff and "+new first\r\n" in diff.diff
    assert "other.txt" not in diff.diff
    with pytest.raises(CheckpointError, match="not approved"):
        service.apply(
            checkpoint, task_id=task, lease_id=lease, approval_id=edit_approval
        )
    accepted = change(fixture, checkpoint, ChangeAction.APPLY)
    assert (project / "first.txt").read_bytes() == b"new first\r\n"
    assert (project / "other.txt").read_bytes() == b"keep this"
    with pytest.raises(CheckpointError, match="not approved"):
        service.rollback(checkpoint, task_id=task, lease_id=lease, approval_id=accepted)
    queue.finish(task, lease, TransitionEvent.SUCCEED, result={}, cancelled_result={})
    owner_edit = b"owner changed the unmodified snapshot entry"
    (project / "second.txt").write_bytes(owner_edit)
    recovery = queue.enqueue(
        goal="Rollback fixture",
        project_id=project_id,
        idempotency_key="rollback",
        prepare_mock=True,
    )
    active = queue.claim(recovery.id, WorkerPool.LOCAL)
    assert active is not None and active.lease_id is not None
    rollback = approve(
        approvals, service.scope(checkpoint, ChangeAction.ROLLBACK, task_id=active.id)
    )
    service.rollback(
        checkpoint, task_id=active.id, lease_id=active.lease_id, approval_id=rollback
    )
    assert (project / "first.txt").read_bytes() == b"old first\r\n"
    assert (project / "second.txt").read_bytes() == owner_edit
    assert (
        service.reconcile(checkpoint, task_id=active.id, lease_id=active.lease_id)
        == CheckpointState.ROLLED_BACK
    )


def test_apply_checks_all_files_before_touching_any_and_keeps_approval_on_conflict(
    fixture,
):
    _, project, _, _, approvals, service, task, lease = fixture
    checkpoint, _ = preview(fixture)
    token = approve(
        approvals, service.scope(checkpoint, ChangeAction.APPLY, task_id=task)
    )
    (project / "second.txt").write_bytes(b"user edit")
    with pytest.raises(CheckpointConflict):
        service.apply(checkpoint, task_id=task, lease_id=lease, approval_id=token)
    assert (project / "first.txt").read_bytes() == b"old first\r\n"
    assert (project / "second.txt").read_bytes() == b"user edit"
    (project / "second.txt").write_bytes(b"old second")
    service.apply(checkpoint, task_id=task, lease_id=lease, approval_id=token)
    assert (project / "second.txt").read_bytes() == b"new second"


def test_rollback_conflict_preserves_user_edit_and_other_applied_file(fixture):
    _, project, _, _, approvals, service, task, lease = fixture
    checkpoint, _ = preview(fixture)
    change(fixture, checkpoint, ChangeAction.APPLY)
    token = approve(
        approvals, service.scope(checkpoint, ChangeAction.ROLLBACK, task_id=task)
    )
    (project / "second.txt").write_bytes(b"owner followed up")
    with pytest.raises(CheckpointConflict):
        service.rollback(checkpoint, task_id=task, lease_id=lease, approval_id=token)
    assert (project / "first.txt").read_bytes() == b"new first\r\n"
    assert (project / "second.txt").read_bytes() == b"owner followed up"


def test_locked_mutation_compensates_for_short_write(fixture, monkeypatch):
    _, project, _, _, approvals, service, task, lease = fixture
    checkpoint, _ = preview(fixture)
    token = approve(
        approvals, service.scope(checkpoint, ChangeAction.APPLY, task_id=task)
    )
    write = checkpoints._write_text

    def fail_second(handle, text):
        with pytest.raises(OSError):
            (project / "first.txt").write_bytes(b"concurrent edit")
        if text == "new second":
            write(handle, "partial")
            raise OSError("Synthetic failed write")
        write(handle, text)

    monkeypatch.setattr(checkpoints, "_write_text", fail_second)
    with pytest.raises(CheckpointError, match="did not complete"):
        service.apply(checkpoint, task_id=task, lease_id=lease, approval_id=token)
    assert (project / "first.txt").read_bytes() == b"old first\r\n"
    assert (project / "second.txt").read_bytes() == b"old second"
    assert (
        service.reconcile(checkpoint, task_id=task, lease_id=lease)
        == CheckpointState.PREVIEWED
    )


def test_reconcile_interrupted_intent_only_on_a_complete_known_side(fixture):
    engine, project, _, _, _, service, task, lease = fixture
    checkpoint, _ = preview(fixture)
    with sqlite_write_session(engine) as session:
        session.get_one(ChangeCheckpoint, checkpoint).state = CheckpointState.APPLYING
    (project / "first.txt").write_bytes(b"new first\r\n")
    with pytest.raises(CheckpointRecoveryRequired, match="mixed or changed"):
        service.reconcile(checkpoint, task_id=task, lease_id=lease)
    snapshots = service.recovery_snapshot(checkpoint, task_id=task, lease_id=lease)
    assert snapshots.expected["first.txt"] == "old first\r\n"
    assert snapshots.proposed["first.txt"] == "new first\r\n"
    assert (project / "second.txt").read_bytes() == b"old second"
    (project / "second.txt").write_bytes(b"new second")
    assert (
        service.reconcile(checkpoint, task_id=task, lease_id=lease)
        == CheckpointState.APPLIED
    )


def test_bad_paths_and_removed_workspace_files_fail_closed(fixture):
    _, project, project_id, _, approvals, service, task, lease = fixture
    (project / ".git").mkdir()
    (project / ".git" / "fixture").write_bytes(b"metadata")
    with pytest.raises(CheckpointError, match="repository metadata"):
        service.prepare(task, project_id, (".git/fixture",))
    with pytest.raises(UnsafePathError):
        service.prepare(task, project_id, ("../runtime/fixture.db",))
    checkpoint = service.prepare(task, project_id, ("first.txt",))
    token = approve(
        approvals, service.scope(checkpoint, ChangeAction.EDIT, task_id=task)
    )
    with pytest.raises(UnsafePathError):
        with service.edit(
            checkpoint, task_id=task, lease_id=lease, approval_id=token
        ) as export:
            (export.directory / "first.txt").unlink()
    assert (
        service.reconcile(checkpoint, task_id=task, lease_id=lease)
        == CheckpointState.PREPARED
    )
    assert (project / "first.txt").read_bytes() == b"old first\r\n"


def test_no_op_has_empty_preview_and_ignores_abandoned_workspace(fixture):
    engine, project, project_id, _, approvals, service, task, lease = fixture
    checkpoint = service.prepare(task, project_id, ("first.txt",))
    abandoned = Path(engine.url.database).parent / "workspaces" / str(checkpoint)
    abandoned.mkdir(parents=True)
    token = approve(
        approvals, service.scope(checkpoint, ChangeAction.EDIT, task_id=task)
    )
    with service.edit(
        checkpoint, task_id=task, lease_id=lease, approval_id=token
    ) as export:
        assert export.directory.parent != abandoned
    assert abandoned.is_dir()
    assert service.preview(checkpoint).diff == ""
    assert (
        service.reconcile(checkpoint, task_id=task, lease_id=lease)
        == CheckpointState.NO_CHANGES
    )
    with pytest.raises(CheckpointError, match="required state"):
        service.scope(checkpoint, ChangeAction.APPLY, task_id=task)
    assert (project / "first.txt").read_bytes() == b"old first\r\n"


def test_missing_lease_is_checked_before_locking_project_files(fixture, monkeypatch):
    _, _, _, _, approvals, service, task, _ = fixture
    checkpoint, _ = preview(fixture)
    token = approve(
        approvals, service.scope(checkpoint, ChangeAction.APPLY, task_id=task)
    )

    def unexpected(*args, **kwargs):
        pytest.fail("A caller without the lease tried to open a project file.")

    monkeypatch.setattr(checkpoints, "_open_verified_file", unexpected)
    with pytest.raises(CheckpointError, match="active in-scope task"):
        service.apply(checkpoint, task_id=task, lease_id=uuid4(), approval_id=token)


def test_expiry_after_intent_preserves_snapshot_and_all_working_files(
    fixture, monkeypatch
):
    engine, project, _, _, approvals, service, task, lease = fixture
    checkpoint, _ = preview(fixture)
    token = approve(
        approvals, service.scope(checkpoint, ChangeAction.APPLY, task_id=task)
    )
    write_locked = service._write_locked
    after_expiry = approvals.now() + timedelta(minutes=1)

    def expire_before_write(*args):
        monkeypatch.setattr(approvals, "now", lambda: after_expiry)
        return write_locked(*args)

    monkeypatch.setattr(service, "_write_locked", expire_before_write)
    with pytest.raises(CheckpointError, match="did not complete"):
        service.apply(checkpoint, task_id=task, lease_id=lease, approval_id=token)
    assert (project / "first.txt").read_bytes() == b"old first\r\n"
    assert (project / "second.txt").read_bytes() == b"old second"
    with Session(engine) as session:
        assert (
            session.get_one(ChangeCheckpoint, checkpoint).state
            == CheckpointState.PREVIEWED
        )
