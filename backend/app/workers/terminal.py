"""Run the fixed project syntax check on a digest-verified workspace copy."""

import asyncio
import re
import sys
from hashlib import sha256
from pathlib import Path
from textwrap import dedent
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.db.models import Approval, Task
from app.execution.workspace import (
    ApprovedFile,
    WorkspaceExportError,
    isolated_workspace,
    snapshot_approved_file,
)
from app.projects import ProjectUnavailableError, resolve_project_directory
from app.security.approvals import ApprovalService, ApprovalStatus, ExecutionChecks
from app.security.paths import (
    UnsafePathError,
    resolve_under_root,
    validate_project_root,
)
from app.security.policy import (
    TERMINAL_ACTION,
    TERMINAL_WORKER,
    ActionScope,
    TerminalScope,
)
from app.workers.base import (
    EventSink,
    ResultStatus,
    WorkerHealth,
    WorkerRequest,
    WorkerResult,
)
from app.workers.process_runner import ProcessStatus, run_process

_REQUEST = re.compile(
    r"(?:check python syntax|ตรวจ\s*syntax\s*python)"
    r"(?:(?:\s+for\s+|\s*ของ\s*)(?P<project>[^\r\n]{1,160}))?",
    re.IGNORECASE,
)
_SOURCE_DIRS = ("backend/app", "backend/tests", "src", "tests")
_MAX_ENTRIES = 1000
_MAX_FILES = 100
_MAX_FILE_BYTES = 128 * 1024
_OUTPUT_BYTES = 4096
TIMEOUT_SECONDS = 10

# This is host code loaded with the worker. Project source is parsed as bytes.
_SYNTAX_CHECK = dedent("""\
    import ast
    from pathlib import Path

    files = sorted(Path('.').rglob('*.py'))
    failures = 0
    for source in files:
        try:
            ast.parse(source.read_bytes(), filename=source.as_posix())
        except (SyntaxError, ValueError) as error:
            failures += 1
            line = getattr(error, 'lineno', None)
            print(f'{source.as_posix()}:{line or 1}: invalid Python syntax')
    print(f'Checked {len(files)} Python file(s). Syntax failures: {failures}.')
    raise SystemExit(int(bool(failures) or not files))
    """)


def syntax_request(message: str) -> re.Match[str] | None:
    return _REQUEST.fullmatch(message.strip())


def _sources(root: Path) -> tuple[ApprovedFile, ...]:
    files: list[ApprovedFile] = []
    directories = [
        resolve_under_root(root, name)
        for name in _SOURCE_DIRS
        if (root / name).exists()
    ]
    remaining = _MAX_ENTRIES
    while directories:
        for entry in directories.pop().iterdir():
            remaining -= 1
            if remaining < 0:
                raise WorkspaceExportError("The source scan exceeds the entry limit.")
            if entry.name.startswith(".") or entry.name == "__pycache__":
                continue
            relative = entry.relative_to(root).as_posix()
            if entry.is_dir():
                directories.append(resolve_under_root(root, relative))
            elif entry.suffix.casefold() == ".py":
                if len(files) >= _MAX_FILES:
                    raise WorkspaceExportError(
                        "Too many source files for a Terminal check."
                    )
                source = resolve_under_root(root, relative)
                files.append(snapshot_approved_file(source, relative, _MAX_FILE_BYTES))
    if not files:
        raise WorkspaceExportError("No Python sources in the supported directories.")
    return tuple(sorted(files, key=lambda file: file.relative_path))


def syntax_scope(
    session: Session, data_dir: Path, task_id: UUID, project_id: UUID
) -> ActionScope:
    root = resolve_project_directory(session, project_id=project_id, relative_path=".")
    cwd = validate_project_root(data_dir) / "workspaces" / str(task_id) / "files"
    executable = (Path(sys.base_exec_prefix) / "python.exe").resolve(strict=True)
    files = _sources(root)
    return ActionScope(
        task_id,
        *TERMINAL_ACTION,
        TERMINAL_WORKER,
        project_id=project_id,
        files=tuple(file.relative_path for file in files),
        data=tuple(file.sha256 for file in files),
        terminal=TerminalScope(
            (str(executable), "-I", "-S", "-X", "utf8", "-"),
            str(cwd),
            str(root),
            sha256(_SYNTAX_CHECK.encode("utf-8")).hexdigest(),
            TIMEOUT_SECONDS,
        ),
    )


class ProjectTerminalWorker:
    name = TERMINAL_WORKER
    is_mock = False

    def __init__(
        self, engine: Engine, data_dir: Path, approvals: ApprovalService
    ) -> None:
        self._engine = engine
        self._data_dir = data_dir
        self._approvals = approvals
        self._active: dict[UUID, asyncio.Event] = {}

    async def health(self) -> WorkerHealth:
        return (
            WorkerHealth.AVAILABLE
            if sys.platform == "win32"
            else WorkerHealth.UNAVAILABLE
        )

    async def cancel(self, task_id: UUID) -> None:
        if cancel := self._active.get(task_id):
            cancel.set()

    async def run(self, request: WorkerRequest, emit: EventSink) -> WorkerResult:
        failure = WorkerResult(
            ResultStatus.FAILED,
            "The approved Terminal scope is unavailable.",
            False,
            "terminal_scope_unavailable",
        )
        if request.lease_id is None:
            return failure
        cancel = asyncio.Event()
        self._active[request.task_id] = cancel
        try:
            with Session(self._engine) as session:
                task = session.get(Task, request.task_id)
                approval = session.scalar(
                    select(Approval).where(
                        Approval.task_id == request.task_id,
                        Approval.status == ApprovalStatus.APPROVED,
                    )
                )
                if task is None or task.project_id is None or approval is None:
                    return failure
                project_id, approval_id = task.project_id, approval.id
                scope = syntax_scope(session, self._data_dir, task.id, project_id)
                terminal = scope.terminal
                if terminal is None or scope.payload() != approval.scope_json:
                    return failure
                files = tuple(
                    ApprovedFile(path, digest)
                    for path, digest in zip(scope.files, scope.data, strict=True)
                )
                # Release the read transaction before consuming the approval.
                session.rollback()
                with isolated_workspace(
                    session,
                    data_dir=self._data_dir,
                    project_id=project_id,
                    task_id=request.task_id,
                    approved_files=files,
                    max_file_bytes=_MAX_FILE_BYTES,
                ) as export:
                    session.rollback()
                    if str(
                        export.directory
                    ) != terminal.cwd or not self._approvals.authorize(
                        scope,
                        lease_id=request.lease_id,
                        approval_id=approval_id,
                        checks=ExecutionChecks(isolated_workspace=True),
                    ):
                        return failure
                    result = await run_process(
                        terminal.argv,
                        cwd=export.directory,
                        timeout=min(request.timeout_seconds, terminal.timeout_seconds),
                        max_output_bytes=_OUTPUT_BYTES,
                        cancel=cancel,
                        stdin_text=_SYNTAX_CHECK,
                    )
        except (OSError, RuntimeError, UnsafePathError, ProjectUnavailableError):
            return failure
        finally:
            self._active.pop(request.task_id, None)
        if result.status == ProcessStatus.CANCELLED:
            return WorkerResult(
                ResultStatus.CANCELLED, "Terminal task cancelled.", False
            )
        if result.status == ProcessStatus.TIMED_OUT:
            return WorkerResult(
                ResultStatus.TIMED_OUT, "Terminal deadline reached.", False
            )
        succeeded = result.returncode == 0
        return WorkerResult(
            ResultStatus.SUCCEEDED if succeeded else ResultStatus.FAILED,
            "Python syntax check passed."
            if succeeded
            else "Python syntax check failed.",
            False,
            None if succeeded else "python_syntax_failed",
            {
                "steps": [
                    {
                        "tool": "project_terminal",
                        "output": {
                            "stdout": result.stdout.decode("utf-8", errors="replace"),
                            "exit_code": result.returncode,
                            "truncated": result.truncated,
                        },
                    }
                ]
            },
        )
