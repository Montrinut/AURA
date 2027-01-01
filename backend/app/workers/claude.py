"""Run Claude Code with read-only tools in a policy-approved workspace."""

import asyncio
import json
import re
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Protocol, TypedDict
from uuid import UUID

from app.execution.workspace import WorkspaceExport, WorkspaceExportError
from app.workers.base import (
    EventSink,
    ResultStatus,
    WorkerHealth,
    WorkerRequest,
    WorkerResult,
)
from app.workers.chat_review import review_input
from app.workers.cli_edit import RecordProposal, stage_cli_edit
from app.workers.process_runner import ProcessResult, ProcessStatus, run_process
from app.workers.resolve import CLIProvider, check_cli_health, resolve_cli

_READ_TOOLS = "Read,Glob,Grep"
_OUTPUT_BYTES = 1024 * 1024
_ANSWER_CHARS = 16_384
_AUTH = re.compile(
    r"\b(?:authentication_(?:error|failed)|unauthorized|authentication required|not logged in|"
    r"please (?:run /login|log in|sign in)|(?:status(?: code)?|http|api error)\s*[:=]?\s*401)\b",
    re.IGNORECASE,
)
_RATE = re.compile(
    r"\b(?:rate_limit(?:_error)?|rate limit(?:ed)?|too many requests|usage limit|"
    r"(?:status(?: code)?|http|api error)\s*[:=]?\s*429)\b",
    re.IGNORECASE,
)
_KNOWN_EVENTS = {"assistant", "user", "system", "stream_event", "rate_limit_event"}


class _InputOptions(TypedDict, total=False):
    stdin_text: str


class ClaudeRunner(Protocol):
    async def __call__(
        self,
        argv: Sequence[str],
        *,
        cwd: Path,
        timeout: float,
        max_output_bytes: int,
        cancel: asyncio.Event | None = None,
        stdin_text: str | None = None,
    ) -> ProcessResult: ...


def _match_error(text: object) -> str | None:
    if isinstance(text, str):
        if _AUTH.search(text):
            return "auth_required"
        if _RATE.search(text):
            return "rate_limited"
    return None


def _error_code(error: object) -> str | None:
    if isinstance(error, dict):
        return _match_error(error.get("type")) or _match_error(error.get("message"))
    return _match_error(error)


def _failure(
    code: str,
    summary: str,
    *,
    status: ResultStatus = ResultStatus.FAILED,
    details: dict[str, object] | None = None,
) -> WorkerResult:
    return WorkerResult(status, summary, False, code, details)


def _result(process: ProcessResult) -> WorkerResult:
    if process.status == ProcessStatus.CANCELLED:
        return _failure(
            "cancelled", "Claude Code was cancelled.", status=ResultStatus.CANCELLED
        )
    if process.status == ProcessStatus.TIMED_OUT:
        return _failure(
            "timeout", "Claude Code timed out.", status=ResultStatus.TIMED_OUT
        )

    terminal: dict[str, object] = {}
    unknown = 0
    invalid = False
    error_code = None
    for line in process.stdout.split(b"\n"):
        if not line.strip():
            continue
        try:
            event = json.loads(line.decode("utf-8"))
        except (ValueError, RecursionError):
            invalid = True
            continue
        if not isinstance(event, dict):
            invalid = True
            continue
        kind = event.get("type")
        if kind == "result":
            terminal = event
        elif kind == "error":
            error_code = (
                _error_code(event.get("error"))
                or _error_code(event.get("message"))
                or error_code
            )
        elif kind == "assistant":
            error_code = _error_code(event.get("error")) or error_code
        elif not isinstance(kind, str) or kind not in _KNOWN_EVENTS:
            unknown += 1

    details: dict[str, object] = {}
    if unknown:
        details["unknown_events"] = {"count": unknown, "event": "[redacted]"}
    answer = terminal.get("result")
    subtype = terminal.get("subtype")
    failed = terminal.get("is_error") is True or (
        isinstance(subtype, str) and subtype.startswith("error_")
    )
    if process.returncode != 0 or failed:
        if failed:
            api_status = terminal.get("api_error_status")
            if api_status == 401:
                error_code = "auth_required"
            elif api_status == 429:
                error_code = "rate_limited"
            else:
                error_code = _error_code(answer) or error_code
            errors = terminal.get("errors")
            if isinstance(errors, list):
                for error in errors:
                    error_code = error_code or _error_code(error)
        code = error_code or _error_code(
            process.stderr.decode("utf-8", errors="replace")
        )
        if code == "auth_required":
            return _failure(
                code, "Claude Code requires sign-in.", details=details or None
            )
        if code == "rate_limited":
            return _failure(
                code, "Claude Code reported a rate limit.", details=details or None
            )
        return _failure(
            "claude_failed", "Claude Code did not complete.", details=details or None
        )
    if (
        process.truncated
        or invalid
        or terminal.get("is_error") is not False
        or subtype != "success"
        or not isinstance(answer, str)
        or not answer.strip()
    ):
        return _failure(
            "invalid_output",
            "Claude Code output was incomplete or invalid.",
            details=details or None,
        )
    details["answer"] = answer.encode("utf-8", errors="replace").decode("utf-8")[
        :_ANSWER_CHARS
    ]
    return WorkerResult(
        ResultStatus.SUCCEEDED, "Claude Code completed.", False, details=details
    )


class ClaudeWorker:
    """Internal adapter. The caller must authorize cloud use and workspace export."""

    name = "claude"
    is_mock = False

    def __init__(
        self,
        trusted_roots: Sequence[Path],
        open_approved_workspace: Callable[
            [WorkerRequest], AbstractContextManager[WorkspaceExport]
        ],
        *,
        runner: ClaudeRunner = run_process,
        input_only: bool = False,
        record_proposal: RecordProposal | None = None,
    ) -> None:
        self._roots = tuple(trusted_roots)
        self._open_approved_workspace = open_approved_workspace
        self._runner = runner
        self._input_only = input_only
        self._record_proposal = record_proposal
        self._active: dict[UUID, asyncio.Event] = {}

    async def health(self) -> WorkerHealth:
        return (
            await check_cli_health(CLIProvider.CLAUDE, self._roots, runner=self._runner)
        ).status

    async def cancel(self, task_id: UUID) -> None:
        if event := self._active.get(task_id):
            event.set()

    async def run(self, request: WorkerRequest, emit: EventSink) -> WorkerResult:
        if request.lease_id is None:
            return _failure("workspace_denied", "Claude Code requires a task lease.")
        if (
            not request.prompt.strip()
            or request.prompt == "-"
            or "\x00" in request.prompt
        ):
            return _failure("invalid_prompt", "Claude Code requires a valid prompt.")
        cli = resolve_cli(CLIProvider.CLAUDE, self._roots)
        if cli is None:
            return _failure("unavailable", "The trusted Claude Code CLI was not found.")
        if request.task_id in self._active:
            return _failure(
                "already_running", "Claude Code is already running this task."
            )

        cancel = asyncio.Event()
        self._active[request.task_id] = cancel
        try:
            with self._open_approved_workspace(request) as export:
                if export.propose_edit and not self._input_only:
                    raise WorkspaceExportError("CLI edit proposals require input-only mode.")
                cwd = export.directory
                prompt: tuple[str, ...] = ("--", request.prompt)
                input_options: _InputOptions = {}
                tools = _READ_TOOLS
                denied_tools = "mcp__*"
                setting_options: tuple[str, ...] = ()
                if self._input_only:
                    cwd = export.directory.parent / "cli"
                    prompt = ()
                    tools, denied_tools = "", "*"
                    setting_options = (
                        "--setting-sources", "",
                        "--settings", '{"disableAllHooks":true}',
                    )
                    input_options["stdin_text"] = review_input(export, request.prompt)
                process = await self._runner(
                    (
                        *cli,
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
                        tools,
                        "--allowedTools",
                        tools,
                        "--strict-mcp-config",
                        "--disallowedTools",
                        denied_tools,
                        "--no-session-persistence",
                        *setting_options,
                        *prompt,
                    ),
                    cwd=cwd,
                    timeout=request.timeout_seconds,
                    max_output_bytes=_OUTPUT_BYTES,
                    cancel=cancel,
                    **input_options,
                )
                result = stage_cli_edit(
                    _result(process), export, cancelled=cancel.is_set(),
                    request=request, record=self._record_proposal,
                )
        except (PermissionError, WorkspaceExportError):
            return _failure(
                "workspace_denied", "The approved workspace could not be used."
            )
        except FileNotFoundError:
            return _failure(
                "unavailable",
                "The trusted Claude Code CLI or workspace was unavailable.",
            )
        except OSError:
            return _failure("claude_failed", "Claude Code could not be started.")
        finally:
            del self._active[request.task_id]

        if result.status == ResultStatus.SUCCEEDED:
            await emit(100)
        return result
