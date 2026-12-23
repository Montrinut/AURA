import asyncio
import json
import sys
from pathlib import Path

import pytest

from app.workers import process_runner
from app.workers.process_runner import ProcessStatus, run_process

pytestmark = pytest.mark.skipif(
    sys.platform != "win32", reason="Windows Job Objects require Windows"
)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
@pytest.mark.parametrize("exit_code", [7, -1073741819])
async def test_argv_cwd_exit_code_and_minimal_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, exit_code: int
) -> None:
    monkeypatch.setenv("AURA_TEST_PARENT_ONLY", "not forwarded")
    argument = 'spaces & | "quotes" ภาษาไทย'
    result = await run_process(
        [
            sys.executable,
            "-X",
            "utf8",
            "-c",
            "import json, os, sys; print(json.dumps([sys.argv[1], os.getcwd(), "
            f"os.getenv('AURA_TEST_PARENT_ONLY'), sys.stdin.read()])); sys.exit({exit_code})",
            argument,
        ],
        cwd=tmp_path,
        timeout=10,
    )
    assert result.status == ProcessStatus.EXITED
    assert result.returncode == exit_code % 2**32
    assert not result.truncated and not result.stderr
    forwarded, cwd, inherited, stdin = json.loads(result.stdout)
    assert (
        forwarded == argument
        and Path(cwd) == tmp_path
        and inherited is None
        and stdin == ""
    )


@pytest.mark.anyio
async def test_delivers_bounded_utf8_stdin_inside_runner(tmp_path: Path) -> None:
    text = "เนื้อหา\n" * 2400
    result = await run_process(
        [
            sys.executable,
            "-c",
            "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())",
        ],
        cwd=tmp_path,
        timeout=10,
        stdin_text=text,
    )
    assert result.status == ProcessStatus.EXITED and result.returncode == 0
    assert result.stdout == text.encode("utf-8")
    with pytest.raises(ValueError, match="stdin exceeds"):
        await run_process(
            [sys.executable],
            cwd=tmp_path,
            timeout=10,
            stdin_text="x" * (process_runner.MAX_STDIN_BYTES + 1),
        )


@pytest.mark.anyio
async def test_streams_both_pipes_and_drains_after_combined_limit(
    tmp_path: Path,
) -> None:
    streamed = {"stdout": bytearray(), "stderr": bytearray()}

    def collect(name: str, chunk: bytes) -> None:
        streamed[name].extend(chunk)

    result = await run_process(
        [
            sys.executable,
            "-c",
            "import sys; sys.stderr.buffer.write(b'err'); sys.stderr.flush(); "
            "sys.stdout.buffer.write(b'out'); sys.stdout.flush(); "
            "import time; time.sleep(0.25); sys.stderr.buffer.write(b'e' * 262144); "
            "sys.stdout.buffer.write(b'o' * 262144)",
        ],
        cwd=tmp_path,
        timeout=10,
        max_output_bytes=4096,
        on_output=collect,
    )
    assert result.status == ProcessStatus.EXITED and result.returncode == 0
    assert result.truncated and len(result.stdout) + len(result.stderr) == 4096
    assert result.stdout.startswith(b"out") and result.stderr.startswith(b"err")
    assert streamed == {"stdout": result.stdout, "stderr": result.stderr}


@pytest.mark.anyio
@pytest.mark.parametrize("termination", ["cancel", "timeout", "task_cancel", "exit"])
async def test_job_reaps_a_real_process_tree(tmp_path: Path, termination: str) -> None:
    import win32api
    import win32con
    import win32event

    leaf = "import os,time; print('leaf', os.getpid(), flush=True); time.sleep(60)"
    middle = (
        "import os,subprocess,sys,time; print('middle', os.getpid(), flush=True); "
        f"subprocess.Popen([sys.executable, '-c', {leaf!r}], shell=False); time.sleep(60)"
    )
    leaf_confirmed = tmp_path / "leaf-confirmed"
    tail = (
        f"\nwhile not os.path.exists({str(leaf_confirmed)!r}): time.sleep(0.02)"
        if termination == "exit"
        else "; time.sleep(60)"
    )
    root = (
        "import os,subprocess,sys,time; print('root', os.getpid(), flush=True); "
        f"subprocess.Popen([sys.executable, '-c', {middle!r}], shell=False)" + tail
    )
    cancel = asyncio.Event()
    ready = asyncio.Event()
    buffer = bytearray()
    handles = {}

    def collect(name: str, chunk: bytes) -> None:
        if name != "stdout":
            return
        buffer.extend(chunk)
        while b"\n" in buffer:
            line, _, rest = buffer.partition(b"\n")
            buffer[:] = rest
            label, pid = bytes(line).split()
            handles[label] = win32api.OpenProcess(win32con.SYNCHRONIZE, False, int(pid))
        if handles.keys() == {b"root", b"middle", b"leaf"}:
            ready.set()
            if termination == "cancel":
                cancel.set()
            if termination == "exit":
                leaf_confirmed.touch()

    operation = asyncio.create_task(
        run_process(
            [sys.executable, "-c", root],
            cwd=tmp_path,
            timeout=3 if termination == "timeout" else 10,
            cancel=cancel,
            on_output=collect,
        )
    )
    try:
        if termination == "task_cancel":
            await asyncio.wait_for(ready.wait(), timeout=5)
            operation.cancel()
            with pytest.raises(asyncio.CancelledError):
                await operation
        else:
            result = await asyncio.wait_for(operation, timeout=15)
            status = {
                "timeout": ProcessStatus.TIMED_OUT,
                "cancel": ProcessStatus.CANCELLED,
                "exit": ProcessStatus.EXITED,
            }[termination]
            assert result.status == status, result.stderr
        assert ready.is_set()
        # Windows signals individual process handles asynchronously after job termination.
        signaled = await asyncio.to_thread(
            win32event.WaitForMultipleObjects, tuple(handles.values()), True, 2000
        )
        assert signaled == win32event.WAIT_OBJECT_0
    finally:
        if not operation.done():
            operation.cancel()
            await asyncio.gather(operation, return_exceptions=True)
        for handle in handles.values():
            handle.Close()


@pytest.mark.anyio
@pytest.mark.parametrize("termination", ["timeout", "cancel", "task_cancel"])
async def test_stop_during_launcher_startup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, termination: str
) -> None:
    from asyncio.base_subprocess import BaseSubprocessTransport

    import win32api
    import win32con
    import win32event

    connected = asyncio.Event()
    release = asyncio.Event()
    finished = asyncio.Event()
    cancel = asyncio.Event()
    handle = None
    connect_pipes = BaseSubprocessTransport._connect_pipes
    loop = asyncio.get_running_loop()

    async def delay_startup(transport, waiter):
        nonlocal handle
        try:
            # Finish real Windows pipe setup but withhold the Proactor startup
            # notification while the launcher is alive and gated on stdin.
            pipes_ready = loop.create_future()
            await connect_pipes(transport, pipes_ready)
            await pipes_ready
            handle = win32api.OpenProcess(
                win32con.SYNCHRONIZE, False, transport.get_pid()
            )
            connected.set()
            await release.wait()
            if not waiter.done():
                waiter.set_result(None)
        finally:
            finished.set()

    monkeypatch.setattr(BaseSubprocessTransport, "_connect_pipes", delay_startup)
    operation = asyncio.create_task(
        run_process(
            [sys.executable, "-c", "import pathlib; pathlib.Path('started').touch()"],
            cwd=tmp_path,
            timeout=1 if termination == "timeout" else 30,
            cancel=cancel,
        )
    )
    try:
        await asyncio.wait_for(connected.wait(), timeout=3)
        if termination == "task_cancel":
            operation.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(operation, timeout=4)
        else:
            if termination == "cancel":
                cancel.set()
            result = await asyncio.wait_for(operation, timeout=4)
            expected = (
                ProcessStatus.CANCELLED
                if termination == "cancel"
                else ProcessStatus.TIMED_OUT
            )
            assert result.status == expected and result.returncode is None
        assert handle is not None
        assert win32event.WaitForSingleObject(handle, 0) == win32event.WAIT_OBJECT_0
        assert not (tmp_path / "started").exists()
    finally:
        release.set()
        if not operation.done():
            operation.cancel()
        await asyncio.gather(operation, return_exceptions=True)
        if connected.is_set():
            await asyncio.wait_for(finished.wait(), timeout=3)
        if handle is not None:
            handle.Close()


@pytest.mark.anyio
async def test_cancel_when_launcher_is_returned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cancel = asyncio.Event()
    create = asyncio.create_subprocess_exec
    launcher = None

    async def spawn_and_cancel(*args, **kwargs):
        nonlocal launcher
        launcher = await create(*args, **kwargs)
        cancel.set()
        return launcher

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn_and_cancel)
    result = await run_process(
        [sys.executable, "-c", "import pathlib; pathlib.Path('started').touch()"],
        cwd=tmp_path,
        timeout=5,
        cancel=cancel,
    )
    assert result.status == ProcessStatus.CANCELLED
    assert launcher is not None and launcher.returncode is not None
    assert not (tmp_path / "started").exists()


@pytest.mark.anyio
async def test_assignment_failure_never_starts_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = tmp_path / "started"

    def reject_assignment(job: int, pid: int) -> None:
        raise RuntimeError("Job assignment rejected by test")

    monkeypatch.setattr(process_runner, "_assign_job", reject_assignment)
    with pytest.raises(RuntimeError, match="Job assignment rejected"):
        await run_process(
            [sys.executable, "-c", "import pathlib; pathlib.Path('started').touch()"],
            cwd=tmp_path,
            timeout=5,
        )
    assert not marker.exists()


@pytest.mark.anyio
async def test_pre_cancel_and_reject_shell_or_relative_executable(
    tmp_path: Path,
) -> None:
    cancel = asyncio.Event()
    cancel.set()
    result = await run_process([sys.executable], cwd=tmp_path, timeout=5, cancel=cancel)
    assert result.status == ProcessStatus.CANCELLED and result.returncode is None
    with pytest.raises(ValueError, match="absolute paths"):
        await run_process(["python.exe"], cwd=tmp_path, timeout=5)
    shell = tmp_path / "commands.cmd"
    shell.touch()
    with pytest.raises(ValueError, match="executable file"):
        await run_process([str(shell)], cwd=tmp_path, timeout=5)


def test_windows_selector_loop_is_rejected(tmp_path: Path) -> None:
    """Windows SelectorEventLoop lacks subprocess pipe support. Use Proactor."""
    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        with pytest.raises(RuntimeError, match="Proactor"):
            runner.run(run_process([sys.executable], cwd=tmp_path, timeout=5))
