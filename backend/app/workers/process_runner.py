"""Run trusted worker argv on Windows with bounded output and Job Object cleanup."""

import asyncio
import json
import os
import sys
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from enum import StrEnum
from math import isfinite
from pathlib import Path
from typing import Literal

if sys.platform == "win32":
    import win32api  # type: ignore[import-untyped]
    import win32con  # type: ignore[import-untyped]
    import win32job  # type: ignore[import-untyped]

_LAUNCHER = Path(__file__).with_name("_process_launcher.py").resolve()
_POLL_SECONDS = 0.025
_CLEANUP_SECONDS = 5.0
_CHUNK_BYTES = 8192
_SHELLS = {"cmd.exe", "powershell.exe", "pwsh.exe"}
MAX_STDIN_BYTES = 64 * 1024

StreamName = Literal["stdout", "stderr"]
OutputSink = Callable[[StreamName, bytes], None]


class ProcessStatus(StrEnum):
    EXITED = "exited"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"


@dataclass(frozen=True)
class ProcessResult:
    status: ProcessStatus
    returncode: int | None
    stdout: bytes
    stderr: bytes
    truncated: bool


@dataclass
class _Capture:
    remaining: int
    sink: OutputSink | None
    stdout: bytearray = field(default_factory=bytearray)
    stderr: bytearray = field(default_factory=bytearray)
    truncated: bool = False

    async def drain(self, name: StreamName, reader: asyncio.StreamReader) -> None:
        output = self.stdout if name == "stdout" else self.stderr
        while chunk := await reader.read(_CHUNK_BYTES):
            kept = chunk[: self.remaining]
            self.remaining -= len(kept)
            self.truncated |= len(kept) < len(chunk)
            output.extend(kept)
            if kept and self.sink is not None:
                self.sink(name, kept)

    def result(self, status: ProcessStatus, returncode: int | None) -> ProcessResult:
        return ProcessResult(
            status, returncode, bytes(self.stdout), bytes(self.stderr), self.truncated
        )


def _assign_job(job: int, pid: int) -> None:
    access = win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE
    process = win32api.OpenProcess(access, False, pid)
    try:
        win32job.AssignProcessToJobObject(job, process)
    finally:
        process.Close()


async def _terminate_job(job: int) -> None:
    win32job.TerminateJobObject(job, 1)
    async with asyncio.timeout(_CLEANUP_SECONDS):
        while win32job.QueryInformationJobObject(
            job, win32job.JobObjectBasicAccountingInformation
        )["ActiveProcesses"]:
            await asyncio.sleep(_POLL_SECONDS)


def _stop_requested(
    deadline: float, cancel: asyncio.Event | None
) -> ProcessStatus | None:
    if cancel is not None and cancel.is_set():
        return ProcessStatus.CANCELLED
    if asyncio.get_running_loop().time() >= deadline:
        return ProcessStatus.TIMED_OUT
    return None


async def _wait_for_exit(
    process: asyncio.subprocess.Process,
    readers: Sequence[asyncio.Task[None]],
    deadline: float,
    cancel: asyncio.Event | None,
) -> ProcessStatus:
    loop = asyncio.get_running_loop()
    while True:
        for reader in readers:
            if reader.done():
                reader.result()
        if process.returncode is not None:
            return ProcessStatus.EXITED
        if status := _stop_requested(deadline, cancel):
            return status
        # Process.wait() can wait for inherited pipes after the launcher exits.
        # Detect the exit independently so remaining descendants can be killed.
        await asyncio.sleep(min(_POLL_SECONDS, deadline - loop.time()))


async def run_process(
    argv: Sequence[str],
    *,
    cwd: Path,
    timeout: float,
    max_output_bytes: int = 1024 * 1024,
    cancel: asyncio.Event | None = None,
    on_output: OutputSink | None = None,
    stdin_text: str | None = None,
) -> ProcessResult:
    """Run argv from a trusted adapter. The output sink must be nonblocking."""
    loop = asyncio.get_running_loop()
    if sys.platform != "win32" or not isinstance(loop, asyncio.ProactorEventLoop):
        raise RuntimeError("The Windows process runner requires a Proactor event loop.")
    if isinstance(argv, (str, bytes)) or not argv or any("\x00" in arg for arg in argv):
        raise ValueError("Provide a nonempty argv sequence without NUL characters.")
    executable = Path(argv[0])
    if not executable.is_absolute() or not cwd.is_absolute():
        raise ValueError(
            "The executable and working directory must use absolute paths."
        )
    executable = executable.resolve(strict=True)
    cwd = cwd.resolve(strict=True)
    if (
        not executable.is_file()
        or executable.suffix.lower() != ".exe"
        or executable.name.lower() in _SHELLS
        or not cwd.is_dir()
    ):
        raise ValueError(
            "Provide an executable file and an existing working directory."
        )
    if not isfinite(timeout) or timeout <= 0 or max_output_bytes < 0:
        raise ValueError("The timeout must be positive and the byte limit nonnegative.")
    if stdin_text is not None and len(stdin_text.encode("utf-8")) > MAX_STDIN_BYTES:
        raise ValueError("Worker stdin exceeds the input size limit.")
    capture = _Capture(max_output_bytes, on_output)
    if cancel is not None and cancel.is_set():
        return capture.result(ProcessStatus.CANCELLED, None)

    environment = {"SystemRoot": os.environ["SystemRoot"]}
    # A Windows venv python.exe is a redirector that starts another process
    # before job assignment. Launch the actual base interpreter directly.
    launcher_python = Path(sys.base_exec_prefix) / "python.exe"
    payload = json.dumps(
        {"argv": [str(executable), *argv[1:]], "stdin_text": stdin_text}
    ).encode("ascii")
    deadline = loop.time() + timeout
    job = win32job.CreateJobObject(None, "")
    process: asyncio.subprocess.Process | None = None
    startup: asyncio.Task[asyncio.subprocess.Process] | None = None
    cancellation: asyncio.Task[bool] | None = None
    assigned = False
    readers: list[asyncio.Task[None]] = []
    try:
        limits = win32job.QueryInformationJobObject(
            job, win32job.JobObjectExtendedLimitInformation
        )
        limits["BasicLimitInformation"]["LimitFlags"] = (
            win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        )
        win32job.SetInformationJobObject(
            job, win32job.JobObjectExtendedLimitInformation, limits
        )
        if status := _stop_requested(deadline, cancel):
            return capture.result(status, None)
        startup = asyncio.create_task(
            asyncio.create_subprocess_exec(
                launcher_python,
                "-I",
                "-S",
                str(_LAUNCHER),
                cwd=cwd,
                env=environment,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        )
        if cancel is not None:
            cancellation = asyncio.create_task(cancel.wait())
        completed, _ = await asyncio.wait(
            (startup,) if cancellation is None else (startup, cancellation),
            timeout=max(0, deadline - loop.time()),
            return_when=asyncio.FIRST_COMPLETED,
        )
        if status := _stop_requested(deadline, cancel):
            return capture.result(status, None)
        if cancellation in completed:
            return capture.result(ProcessStatus.CANCELLED, None)
        if startup not in completed:
            return capture.result(ProcessStatus.TIMED_OUT, None)
        process = startup.result()
        assert (
            process.stdin is not None
            and process.stdout is not None
            and process.stderr is not None
        )
        readers = [
            asyncio.create_task(capture.drain("stdout", process.stdout)),
            asyncio.create_task(capture.drain("stderr", process.stderr)),
        ]
        _assign_job(job, process.pid)
        assigned = True
        if status := _stop_requested(deadline, cancel):
            return capture.result(status, None)
        process.stdin.write(payload)
        process.stdin.close()
        status = await _wait_for_exit(process, readers, deadline, cancel)
    finally:
        try:
            if cancellation is not None:
                cancellation.cancel()
            if startup is not None and process is None:
                # Cancellation closes a Proactor transport that was only partly
                # opened. A completed startup may already own a live launcher.
                startup.cancel()
                (started,) = await asyncio.gather(startup, return_exceptions=True)
                if isinstance(started, asyncio.subprocess.Process):
                    process = started
            if assigned:
                await _terminate_job(job)
            elif process is not None and process.returncode is None:
                with suppress(ProcessLookupError):
                    process.kill()
        finally:
            job.Close()
            if process is not None:
                if process.stdin is not None:
                    process.stdin.close()
                async with asyncio.timeout(_CLEANUP_SECONDS):
                    await asyncio.gather(
                        process.wait(), *readers, return_exceptions=True
                    )

    for reader in readers:
        reader.result()
    return capture.result(
        status, process.returncode if status == ProcessStatus.EXITED else None
    )
