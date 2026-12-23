import asyncio
import json
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import pytest

from app.execution.workspace import WorkspaceExport, WorkspaceExportError
from app.workers.base import ResultStatus, WorkerHealth, WorkerRequest
from app.workers.claude import ClaudeWorker
from app.workers.process_runner import ProcessResult, ProcessStatus

FIXTURES = Path(__file__).with_name("fixtures") / "claude"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def workspace_context(tmp_path):
    install = tmp_path / "trusted"
    install.mkdir()
    (install / "claude.exe").touch()
    directory = tmp_path / "snapshot" / "files"
    directory.mkdir(parents=True)
    active = []

    @contextmanager
    def open_workspace(request):
        active.append(request.task_id)
        try:
            yield WorkspaceExport(directory, directory.parent / "manifest.json")
        finally:
            active.remove(request.task_id)

    return install, directory, active, open_workspace


def make_request(prompt="Summarize the approved files"):
    return WorkerRequest(uuid4(), prompt, 10, uuid4())


async def ignore_progress(percent):
    pass


@pytest.mark.anyio
async def test_read_only_argv_and_redacted_result(workspace_context):
    install, directory, active, open_workspace = workspace_context
    request = make_request('--tools "Edit" & ภาษาไทย')
    progress = []

    async def emit(percent):
        progress.append(percent)

    async def runner(argv, *, cwd, timeout, max_output_bytes, cancel):
        assert argv == (
            str(install / "claude.exe"),
            "-p",
            "--output-format",
            "stream-json",
            "--verbose",
            "--restricted",
            "--safe-mode",
            "--disable-slash-commands",
            "--permission-mode",
            "dontAsk",
            "--permission-prompts",
            "none",
            "--tools",
            "Read,Glob,Grep",
            "--allowedTools",
            "Read,Glob,Grep",
            "--strict-mcp-config",
            "--disallowedTools",
            "mcp__*",
            "--no-session-persistence",
            "--",
            request.prompt,
        )
        assert cwd == directory and active == [request.task_id]
        assert timeout == request.timeout_seconds and max_output_bytes == 1024 * 1024
        assert not cancel.is_set()
        return ProcessResult(
            ProcessStatus.EXITED,
            0,
            (FIXTURES / "success.jsonl").read_bytes(),
            b"Synthetic private stderr",
            False,
        )

    result = await ClaudeWorker([install], open_workspace, runner=runner).run(
        request, emit
    )
    assert result.status == ResultStatus.SUCCEEDED and not result.mock
    assert result.details == {
        "answer": "ตรวจเอกสารตัวอย่างแล้ว",
        "unknown_events": {"count": 1, "event": "[redacted]"},
    }
    assert progress == [100] and active == []


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("stdout", "returncode", "stderr", "truncated", "error_code"),
    [
        ("auth_failure.jsonl", 0, b"", False, "auth_required"),
        ("rate_limit.jsonl", 1, b"", False, "rate_limited"),
        (
            b'{"type":"result","subtype":"success","is_error":true,"api_error_status":429}',
            0,
            b"",
            False,
            "rate_limited",
        ),
        (
            b"",
            1,
            b"API Error: 401 Synthetic private diagnostic",
            False,
            "auth_required",
        ),
        (b"", 1, b"Synthetic private failure", False, "claude_failed"),
        (b"{malformed", 0, b"", False, "invalid_output"),
        (b'{"type":"assistant"}', 0, b"", False, "invalid_output"),
        (
            b'{"type":"result","subtype":"success","result":"no status"}',
            0,
            b"",
            False,
            "invalid_output",
        ),
        ("success.jsonl", 0, b"", True, "invalid_output"),
    ],
)
async def test_normalized_failures(
    workspace_context, stdout, returncode, stderr, truncated, error_code
):
    install, _, active, open_workspace = workspace_context

    async def runner(*args, **kwargs):
        output = (FIXTURES / stdout).read_bytes() if isinstance(stdout, str) else stdout
        return ProcessResult(
            ProcessStatus.EXITED, returncode, output, stderr, truncated
        )

    result = await ClaudeWorker([install], open_workspace, runner=runner).run(
        make_request(), ignore_progress
    )
    assert result.status == ResultStatus.FAILED and result.error_code == error_code
    assert "private" not in json.dumps(result.payload()).lower()
    assert not active


@pytest.mark.anyio
async def test_timeout_takes_precedence_over_provider_error(workspace_context):
    install, _, active, open_workspace = workspace_context

    async def runner(*args, **kwargs):
        return ProcessResult(ProcessStatus.TIMED_OUT, None, b"", b"HTTP 429", False)

    result = await ClaudeWorker([install], open_workspace, runner=runner).run(
        make_request(), ignore_progress
    )
    assert result.status == ResultStatus.TIMED_OUT and result.error_code == "timeout"
    assert not active


@pytest.mark.anyio
async def test_cancel_signals_only_the_active_task(workspace_context):
    install, _, active, open_workspace = workspace_context
    running = asyncio.Event()

    async def runner(argv, *, cwd, timeout, max_output_bytes, cancel):
        running.set()
        await cancel.wait()
        return ProcessResult(ProcessStatus.CANCELLED, None, b"", b"", False)

    worker = ClaudeWorker([install], open_workspace, runner=runner)
    request = make_request()
    operation = asyncio.create_task(worker.run(request, ignore_progress))
    try:
        await asyncio.wait_for(running.wait(), timeout=2)
        duplicate = await worker.run(request, ignore_progress)
        assert duplicate.error_code == "already_running"
        await worker.cancel(uuid4())
        assert not operation.done()
        await worker.cancel(request.task_id)
        result = await asyncio.wait_for(operation, timeout=2)
        assert (
            result.status == ResultStatus.CANCELLED and result.error_code == "cancelled"
        )
        assert not active
    finally:
        if not operation.done():
            operation.cancel()
            await asyncio.gather(operation, return_exceptions=True)


@pytest.mark.anyio
async def test_unavailable_cli_or_workspace_fails_closed(workspace_context):
    install, _, _, open_workspace = workspace_context

    def deny(request):
        raise WorkspaceExportError("Synthetic private workspace")

    async def runner(*args, **kwargs):
        pytest.fail("Claude Code must not start")

    missing = ClaudeWorker([], open_workspace, runner=runner)
    assert (
        await missing.run(make_request(), ignore_progress)
    ).error_code == "unavailable"
    worker = ClaudeWorker([install], deny, runner=runner)
    assert (
        await worker.run(make_request(), ignore_progress)
    ).error_code == "workspace_denied"
    no_lease = WorkerRequest(uuid4(), "Inspect files", 10)
    assert (
        await worker.run(no_lease, ignore_progress)
    ).error_code == "workspace_denied"
    assert (
        await worker.run(make_request("-"), ignore_progress)
    ).error_code == "invalid_prompt"


@pytest.mark.anyio
async def test_health_reuses_trusted_version_and_auth_probes(workspace_context):
    install, _, _, open_workspace = workspace_context
    calls = []

    async def runner(argv, *, cwd, timeout, max_output_bytes, cancel=None):
        calls.append(argv[1:])
        if argv[-1] == "--version":
            return ProcessResult(
                ProcessStatus.EXITED, 0, b"2.1.353 (Claude Code)", b"", False
            )
        return ProcessResult(ProcessStatus.EXITED, 1, b'{"loggedIn":false}', b"", False)

    worker = ClaudeWorker([install], open_workspace, runner=runner)
    assert await worker.health() == WorkerHealth.AUTH_REQUIRED
    assert calls == [("--version",), ("auth", "status")]
