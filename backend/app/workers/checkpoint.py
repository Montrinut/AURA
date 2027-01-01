"""Dispatch the three owner-approved checkpoint operations."""

import asyncio
import sys
from pathlib import Path
from textwrap import dedent
from uuid import UUID

from app.execution.checkpoints import (
    ChangeAction,
    CheckpointConflict,
    CheckpointError,
    CheckpointService,
)
from app.execution.workspace import WorkspaceExportError
from app.projects import ProjectUnavailableError
from app.security.paths import UnsafePathError
from app.security.policy import CHECKPOINT_WORKER
from app.workers.base import (
    EventSink,
    ResultStatus,
    WorkerHealth,
    WorkerRequest,
    WorkerResult,
)
from app.workers.process_runner import ProcessStatus, run_process

_CHECKS = dedent("""\
    import json
    from pathlib import Path

    files = sorted(path for path in Path('.').rglob('*') if path.is_file())
    failed = False
    for path in files:
        try:
            text = path.read_bytes().decode('utf-8')
            if path.suffix.lower() == '.py':
                compile(text, path.as_posix(), 'exec', dont_inherit=True)
            elif path.suffix.lower() == '.json':
                json.loads(text)
            else:
                print(f'{path.as_posix()}: unsupported file type')
                failed = True
        except (ValueError, SyntaxError, OSError):
            print(f'{path.as_posix()}: validation failed')
            failed = True
    print(f'Checked {len(files)} file(s).')
    raise SystemExit(int(failed or not files))
    """)


class CheckpointWorker:
    name = CHECKPOINT_WORKER
    is_mock = False

    def __init__(self, service: CheckpointService) -> None:
        self._service = service
        self._active: dict[UUID, asyncio.Event] = {}

    async def health(self) -> WorkerHealth:
        return WorkerHealth.AVAILABLE

    async def cancel(self, task_id: UUID) -> None:
        if event := self._active.get(task_id):
            event.set()

    async def run(self, request: WorkerRequest, emit: EventSink) -> WorkerResult:
        if request.lease_id is None:
            return self._failed("checkpoint_unavailable")
        cancel = asyncio.Event()
        self._active[request.task_id] = cancel
        try:
            checkpoint_id, action, approval_id = self._service.approved_operation(request.task_id)
            if action == ChangeAction.VERIFY:
                with self._service.verify_copy(
                    checkpoint_id, task_id=request.task_id, lease_id=request.lease_id,
                    approval_id=approval_id,
                ) as export:
                    executable = (Path(sys.base_exec_prefix) / "python.exe").resolve(strict=True)
                    result = await run_process(
                        (str(executable), "-I", "-S", "-X", "utf8", "-"),
                        cwd=export.directory, timeout=min(request.timeout_seconds, 10),
                        max_output_bytes=4096, cancel=cancel, stdin_text=_CHECKS,
                    )
                if result.status == ProcessStatus.CANCELLED:
                    return WorkerResult(ResultStatus.CANCELLED, "Verification cancelled.", False)
                if result.status == ProcessStatus.TIMED_OUT:
                    return WorkerResult(ResultStatus.TIMED_OUT, "Verification timed out.", False, "timeout")
                passed = result.status == ProcessStatus.EXITED and result.returncode == 0
                return WorkerResult(
                    ResultStatus.SUCCEEDED if passed else ResultStatus.FAILED,
                    "Verification passed." if passed else "Verification failed.", False,
                    None if passed else "checkpoint_test_failed",
                    {"output": result.stdout.decode("utf-8", errors="replace")},
                )
            operation = {
                ChangeAction.APPLY: self._service.apply,
                ChangeAction.ROLLBACK: self._service.rollback,
            }.get(action)
            if operation is None:
                return self._failed("checkpoint_unavailable")
            operation(
                checkpoint_id, task_id=request.task_id, lease_id=request.lease_id,
                approval_id=approval_id,
            )
        except CheckpointConflict:
            return self._failed("checkpoint_conflict")
        except (CheckpointError, WorkspaceExportError, UnsafePathError, ProjectUnavailableError, OSError):
            return self._failed("checkpoint_unavailable")
        finally:
            self._active.pop(request.task_id, None)
        return WorkerResult(ResultStatus.SUCCEEDED, "Checkpoint operation completed.", False)

    @staticmethod
    def _failed(code: str) -> WorkerResult:
        return WorkerResult(ResultStatus.FAILED, "The checkpoint operation could not proceed.", False, code)
