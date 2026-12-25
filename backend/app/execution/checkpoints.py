"""Checkpoint and apply approved changes to existing Windows text files."""

import json
import sys
from collections.abc import Iterator, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import datetime
from difflib import unified_diff
from enum import StrEnum
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.db.engine import sqlite_write_session
from app.db.models import ChangeCheckpoint, Task
from app.execution.state_machine import TERMINAL_STATES, TaskState
from app.execution.workspace import (
    ApprovedFile,
    WorkspaceExport,
    WorkspaceExportError,
    _open_verified_file,
    _read_chunks,
    isolated_workspace,
)
from app.projects import resolve_project_directory
from app.security.approvals import ApprovalService, ExecutionChecks
from app.security.paths import (
    UnsafePathError,
    resolve_under_root,
    validate_project_root,
)
from app.security.policy import ActionScope

if sys.platform == "win32":
    import win32file  # type: ignore[import-untyped]

MAX_FILES = 16
MAX_BYTES = 64 * 1024
_METADATA = frozenset({".git", ".hg", ".svn"})


class CheckpointError(RuntimeError):
    """A checkpoint step cannot safely proceed."""


class CheckpointConflict(CheckpointError):
    """The working files differ from the checkpoint or approved proposal."""


class CheckpointRecoveryRequired(CheckpointError):
    """The last operation left an unresolved intent with retained snapshots."""


class ChangeAction(StrEnum):
    EDIT = "edit"
    APPLY = "apply_diff"
    ROLLBACK = "rollback_diff"


class CheckpointState(StrEnum):
    PREPARED = "prepared"
    NO_CHANGES = "no_changes"
    PREVIEWED = "previewed"
    APPLYING = "applying"
    APPLIED = "applied"
    ROLLING_BACK = "rolling_back"
    ROLLED_BACK = "rolled_back"


@dataclass(frozen=True, slots=True)
class DiffPreview:
    checkpoint_id: UUID
    files: tuple[str, ...]
    diff: str


@dataclass(frozen=True, slots=True)
class RecoverySnapshot:
    expected: dict[str, str]
    proposed: dict[str, str]


@dataclass(frozen=True, slots=True)
class _Mutation:
    expected: dict[str, str]
    replacement: dict[str, str]
    previous: CheckpointState
    intent: CheckpointState
    complete: CheckpointState


def _digest(content: str) -> str:
    return sha256(content.encode("utf-8")).hexdigest()


def _read_text(handle: object, limit: int) -> tuple[str, int]:
    raw = bytearray()
    for chunk in _read_chunks(handle, min(MAX_BYTES + 1, limit + 1)):
        raw.extend(chunk)
        if len(raw) > limit:
            raise CheckpointError("Checkpoint contents exceed the byte limit.")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise CheckpointError("Checkpoints require UTF-8 text.") from None
    if "\x00" in text:
        raise CheckpointError("Checkpoints require UTF-8 text.")
    return text, len(raw)


def _write_text(handle: object, content: str) -> None:
    raw = content.encode("utf-8")
    win32file.SetFilePointer(handle, 0, win32file.FILE_BEGIN)
    if raw:
        status, written = win32file.WriteFile(handle, raw)
        if status or written != len(raw):
            raise OSError("A checkpoint file write did not complete.")
    win32file.SetEndOfFile(handle)
    win32file.FlushFileBuffers(handle)


def _task(
    session: Session,
    project_id: UUID,
    task_id: UUID,
    lease_id: UUID | None = None,
    now: datetime | None = None,
) -> Task:
    task = session.get(Task, task_id)
    if (
        task is None
        or task.project_id != project_id
        or task.state in TERMINAL_STATES | {TaskState.CANCEL_REQUESTED}
        or (
            lease_id is not None
            and (
                task.state != TaskState.RUNNING
                or task.lease_id != lease_id
                or task.lease_pool != "local"
                or task.lease_expires_at is None
                or now is None
                or task.lease_expires_at <= now
            )
        )
    ):
        raise CheckpointError("An active in-scope task is required.")
    return task


def _checkpoint(session: Session, checkpoint_id: UUID) -> ChangeCheckpoint:
    row = session.get(ChangeCheckpoint, checkpoint_id)
    if row is None:
        raise CheckpointError("The checkpoint is unavailable.")
    return row


def _project_root(session: Session, row: ChangeCheckpoint) -> Path:
    root = resolve_project_directory(
        session, project_id=row.project_id, relative_path="."
    )
    if root != Path(row.project_root):
        raise CheckpointConflict("The registered project root changed.")
    return root


def _snapshot(root: Path, relative_files: Sequence[str]) -> dict[str, str]:
    if not 1 <= len(relative_files) <= MAX_FILES:
        raise CheckpointError("Select between one and sixteen existing files.")
    seen: set[str] = set()
    contents: dict[str, str] = {}
    remaining = MAX_BYTES
    for relative in relative_files:
        path = resolve_under_root(root, relative)
        name = path.relative_to(root).as_posix()
        if name.casefold() in seen or any(
            part.casefold() in _METADATA for part in path.parts
        ):
            raise CheckpointError(
                "The scope contains a duplicate or repository metadata."
            )
        seen.add(name.casefold())
        with _open_verified_file(path) as handle:
            contents[name], size = _read_text(handle, remaining)
        remaining -= size
    return dict(sorted(contents.items()))


def _scope(row: ChangeCheckpoint, action: ChangeAction, task_id: UUID) -> ActionScope:
    if action == ChangeAction.EDIT:
        if row.state != CheckpointState.PREPARED or row.task_id != task_id:
            raise CheckpointError("The original task must edit a prepared checkpoint.")
        base, proposed = row.baseline, None
    else:
        required = (
            CheckpointState.PREVIEWED
            if action == ChangeAction.APPLY
            else CheckpointState.APPLIED
        )
        if row.state != required or not row.proposal:
            raise CheckpointError("The checkpoint has no change in the required state.")
        proposed = row.proposal
        base = {name: row.baseline[name] for name in proposed}
    binding = json.dumps(
        {
            "checkpoint": str(row.id),
            "root": row.project_root,
            "baseline": {name: _digest(text) for name, text in base.items()},
            "proposal": None
            if proposed is None
            else {name: _digest(text) for name, text in proposed.items()},
        },
        sort_keys=True,
    )
    return ActionScope(
        task_id,
        "source_editor" if action == ChangeAction.EDIT else "git",
        action.value,
        "local",
        project_id=row.project_id,
        files=tuple(base),
        data=(_digest(binding),),
    )


def _mutation(row: ChangeCheckpoint, action: ChangeAction) -> _Mutation:
    assert row.proposal
    base = {name: row.baseline[name] for name in row.proposal}
    if action == ChangeAction.APPLY:
        return _Mutation(
            base,
            row.proposal,
            CheckpointState.PREVIEWED,
            CheckpointState.APPLYING,
            CheckpointState.APPLIED,
        )
    return _Mutation(
        row.proposal,
        base,
        CheckpointState.APPLIED,
        CheckpointState.ROLLING_BACK,
        CheckpointState.ROLLED_BACK,
    )


class CheckpointService:
    """Trusted backend entry point for staged writes and explicit recovery."""

    def __init__(
        self, engine: Engine, approvals: ApprovalService, data_dir: Path
    ) -> None:
        if sys.platform != "win32":
            raise CheckpointError("Checkpoints require Windows file handles.")
        self._engine = engine
        self._approvals = approvals
        self._data_dir = data_dir

    def _require_lease(
        self, session: Session, row: ChangeCheckpoint, task_id: UUID, lease_id: UUID
    ) -> None:
        _task(session, row.project_id, task_id, lease_id, self._approvals.now())

    def prepare(self, task_id: UUID, project_id: UUID, files: Sequence[str]) -> UUID:
        with sqlite_write_session(self._engine) as session:
            _task(session, project_id, task_id)
            root = resolve_project_directory(
                session, project_id=project_id, relative_path="."
            )
            row = ChangeCheckpoint(
                task_id=task_id,
                project_id=project_id,
                project_root=str(root),
                state=CheckpointState.PREPARED,
                baseline=_snapshot(root, files),
            )
            session.add(row)
            session.flush()
            return row.id

    def scope(
        self, checkpoint_id: UUID, action: ChangeAction, *, task_id: UUID
    ) -> ActionScope:
        with Session(self._engine) as session:
            row = _checkpoint(session, checkpoint_id)
            _task(session, row.project_id, task_id)
            _project_root(session, row)
            return _scope(row, action, task_id)

    @contextmanager
    def edit(
        self, checkpoint_id: UUID, *, task_id: UUID, lease_id: UUID, approval_id: UUID
    ) -> Iterator[WorkspaceExport]:
        scope = self.scope(checkpoint_id, ChangeAction.EDIT, task_id=task_id)
        with Session(self._engine) as session, ExitStack() as stack:
            row = _checkpoint(session, checkpoint_id)
            self._require_lease(session, row, task_id, lease_id)
            root = _project_root(session, row)
            runtime = validate_project_root(self._data_dir)
            if runtime.is_relative_to(root) or root.is_relative_to(
                runtime / "workspaces"
            ):
                raise CheckpointError(
                    "The isolated workspace must be outside the project."
                )
            baseline = row.baseline
            export = stack.enter_context(
                isolated_workspace(
                    session,
                    data_dir=runtime,
                    task_id=uuid4(),
                    project_id=row.project_id,
                    approved_files=tuple(
                        ApprovedFile(name, _digest(text))
                        for name, text in baseline.items()
                    ),
                )
            )
            checks = ExecutionChecks(
                isolated_workspace=export.manifest_path.is_file(),
                checkpoint_created=bool(baseline),
            )
            if not self._approvals.authorize(
                scope, lease_id=lease_id, approval_id=approval_id, checks=checks
            ):
                raise CheckpointError("The isolated edit was not approved.")
            yield export
            revised = _snapshot(export.directory, tuple(baseline))
        changes = {
            name: text for name, text in revised.items() if text != baseline[name]
        }
        with sqlite_write_session(self._engine) as session:
            row = _checkpoint(session, checkpoint_id)
            self._require_lease(session, row, task_id, lease_id)
            _project_root(session, row)
            if _scope(row, ChangeAction.EDIT, task_id) != scope:
                raise CheckpointConflict("The checkpoint changed during editing.")
            row.proposal = changes
            row.state = (
                CheckpointState.PREVIEWED if changes else CheckpointState.NO_CHANGES
            )

    def preview(self, checkpoint_id: UUID) -> DiffPreview:
        with Session(self._engine) as session:
            row = _checkpoint(session, checkpoint_id)
            if row.proposal is None:
                raise CheckpointError("The checkpoint has no preview.")
            lines = []
            for name, updated in row.proposal.items():
                for line in unified_diff(
                    row.baseline[name].splitlines(keepends=True),
                    updated.splitlines(keepends=True),
                    fromfile=f"a/{name}",
                    tofile=f"b/{name}",
                ):
                    lines.append(
                        line
                        if line.endswith("\n")
                        else line + "\n\\ No newline at end of file\n"
                    )
            return DiffPreview(row.id, tuple(row.proposal), "".join(lines))

    def apply(
        self, checkpoint_id: UUID, *, task_id: UUID, lease_id: UUID, approval_id: UUID
    ) -> None:
        self._mutate(checkpoint_id, ChangeAction.APPLY, task_id, lease_id, approval_id)

    def rollback(
        self, checkpoint_id: UUID, *, task_id: UUID, lease_id: UUID, approval_id: UUID
    ) -> None:
        self._mutate(
            checkpoint_id, ChangeAction.ROLLBACK, task_id, lease_id, approval_id
        )

    def _mutate(
        self,
        checkpoint_id: UUID,
        action: ChangeAction,
        task_id: UUID,
        lease_id: UUID,
        approval_id: UUID,
    ) -> None:
        with ExitStack() as locks:
            with Session(self._engine) as session:
                row = _checkpoint(session, checkpoint_id)
                self._require_lease(session, row, task_id, lease_id)
                root = _project_root(session, row)
                scope = _scope(row, action, task_id)
                operation = _mutation(row, action)
                checks = ExecutionChecks(
                    isolated_workspace=bool(row.proposal),
                    checkpoint_created=bool(row.baseline),
                )
                handles = {
                    name: locks.enter_context(
                        _open_verified_file(
                            resolve_under_root(root, name), writable=True
                        )
                    )
                    for name in operation.expected
                }
                for name, handle in handles.items():
                    try:
                        current, _ = _read_text(handle, MAX_BYTES)
                    except CheckpointError as exc:
                        raise CheckpointConflict(
                            "A changed file no longer matches its expected contents."
                        ) from exc
                    if current != operation.expected[name]:
                        raise CheckpointConflict(
                            "A changed file no longer matches its expected contents."
                        )
            if not self._approvals.authorize(
                scope, lease_id=lease_id, approval_id=approval_id, checks=checks
            ):
                raise CheckpointError("The exact file change was not approved.")
            with sqlite_write_session(self._engine) as session:
                row = _checkpoint(session, checkpoint_id)
                self._require_lease(session, row, task_id, lease_id)
                _project_root(session, row)
                if _scope(row, action, task_id) != scope:
                    raise CheckpointConflict("The approved change is stale.")
                row.state = operation.intent
            self._write_locked(checkpoint_id, operation, task_id, lease_id, handles)

    def _write_locked(
        self,
        checkpoint_id: UUID,
        operation: _Mutation,
        task_id: UUID,
        lease_id: UUID,
        handles: dict[str, object],
    ) -> None:
        touched: list[str] = []
        try:
            with sqlite_write_session(self._engine) as session:
                row = _checkpoint(session, checkpoint_id)
                self._require_lease(session, row, task_id, lease_id)
                _project_root(session, row)
                if row.state != operation.intent:
                    raise CheckpointConflict(
                        "The checkpoint operation is no longer current."
                    )
                for name, handle in handles.items():
                    touched.append(name)
                    _write_text(handle, operation.replacement[name])
                row.state = operation.complete
        except BaseException as error:
            try:
                for name in reversed(touched):
                    _write_text(handles[name], operation.expected[name])
                with sqlite_write_session(self._engine) as session:
                    row = _checkpoint(session, checkpoint_id)
                    if row.state == operation.intent:
                        row.state = operation.previous
            except Exception as recovery_error:
                raise CheckpointRecoveryRequired(
                    "The operation was interrupted. Its snapshots were retained."
                ) from recovery_error
            if not isinstance(error, Exception):
                raise
            raise CheckpointError(
                "The checkpoint operation did not complete."
            ) from error

    def reconcile(
        self, checkpoint_id: UUID, *, task_id: UUID, lease_id: UUID
    ) -> CheckpointState:
        """Resolve an interrupted intent when every changed file matches one side."""
        with ExitStack() as locks, sqlite_write_session(self._engine) as session:
            row = _checkpoint(session, checkpoint_id)
            self._require_lease(session, row, task_id, lease_id)
            state = CheckpointState(row.state)
            if state not in {CheckpointState.APPLYING, CheckpointState.ROLLING_BACK}:
                return state
            root = _project_root(session, row)
            operation = _mutation(
                row,
                ChangeAction.APPLY
                if state == CheckpointState.APPLYING
                else ChangeAction.ROLLBACK,
            )
            try:
                current = {
                    name: _read_text(
                        locks.enter_context(
                            _open_verified_file(resolve_under_root(root, name))
                        ),
                        MAX_BYTES,
                    )[0]
                    for name in operation.expected
                }
            except (UnsafePathError, CheckpointError, WorkspaceExportError) as error:
                raise CheckpointRecoveryRequired(
                    "A recovery file could not be compared. The snapshots were retained."
                ) from error
            if current == operation.replacement:
                state = operation.complete
            elif current == operation.expected:
                state = operation.previous
            else:
                raise CheckpointRecoveryRequired(
                    "The working files are mixed or changed. The snapshots were retained."
                )
            row.state = state
            return state

    def recovery_snapshot(
        self, checkpoint_id: UUID, *, task_id: UUID, lease_id: UUID
    ) -> RecoverySnapshot:
        """Return both known sides of an interrupted operation to a trusted caller."""
        with Session(self._engine) as session:
            row = _checkpoint(session, checkpoint_id)
            self._require_lease(session, row, task_id, lease_id)
            _project_root(session, row)
            if row.state == CheckpointState.APPLYING:
                action = ChangeAction.APPLY
            elif row.state == CheckpointState.ROLLING_BACK:
                action = ChangeAction.ROLLBACK
            else:
                raise CheckpointError("The checkpoint has no interrupted operation.")
            operation = _mutation(row, action)
            return RecoverySnapshot(operation.expected, operation.replacement)
