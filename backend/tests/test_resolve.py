import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from app.workers.base import WorkerHealth
from app.workers.process_runner import ProcessResult, ProcessStatus
from app.workers.resolve import CLIHealth, CLIProvider, check_cli_health, resolve_cli

pytestmark = pytest.mark.skipif(
    sys.platform != "win32", reason="CLI resolution uses the Windows path guard"
)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def placeholder(root: Path, relative: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    return path


@pytest.mark.parametrize("provider", list(CLIProvider))
def test_resolves_native_cli_only_from_explicit_roots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, provider: CLIProvider
) -> None:
    untrusted = tmp_path / "untrusted"
    trusted = tmp_path / "trusted"
    trusted.mkdir()
    placeholder(untrusted, f"{provider.value}.exe")
    monkeypatch.setenv("PATH", str(untrusted))
    monkeypatch.chdir(untrusted)
    assert resolve_cli(provider, (Path("."), trusted)) is None

    executable = placeholder(trusted, f"{provider.value}.exe")
    assert resolve_cli(provider, (trusted,)) == (str(executable),)


@pytest.mark.parametrize(
    ("provider", "entry"),
    [
        (CLIProvider.CODEX, "node_modules/@openai/codex/bin/codex.js"),
        (CLIProvider.CLAUDE, "node_modules/@anthropic-ai/claude-code/cli-wrapper.cjs"),
        (CLIProvider.CLAUDE, "node_modules/@anthropic-ai/claude-code/cli.js"),
    ],
)
def test_shim_is_replaced_by_trusted_node_and_fixed_package_entry(
    tmp_path: Path, provider: CLIProvider, entry: str
) -> None:
    prefix = tmp_path / "npm prefix"
    node_root = tmp_path / "node root"
    shim = placeholder(prefix, f"{provider.value}.cmd")
    shim.write_text("@echo fixture content must not be interpreted\n", encoding="utf-8")
    payload = placeholder(prefix, entry)
    node = placeholder(node_root, "node.exe")
    assert resolve_cli(provider, (prefix,)) is None
    assert resolve_cli(provider, (prefix, node_root)) == (str(node), str(payload))
    payload.unlink()
    assert resolve_cli(provider, (prefix, node_root)) is None


def test_native_cli_takes_precedence_over_npm_shim(tmp_path: Path) -> None:
    placeholder(tmp_path, "codex.cmd")
    placeholder(tmp_path, "node_modules/@openai/codex/bin/codex.js")
    placeholder(tmp_path, "node.exe")
    executable = placeholder(tmp_path, "codex.exe")
    assert resolve_cli(CLIProvider.CODEX, (tmp_path,)) == (str(executable),)


def result(
    stdout: bytes = b"",
    stderr: bytes = b"",
    *,
    rc: int | None = 0,
    status: ProcessStatus = ProcessStatus.EXITED,
    truncated: bool = False,
) -> ProcessResult:
    return ProcessResult(status, rc, stdout, stderr, truncated)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("provider", "version_line", "auth", "expected"),
    [
        (
            CLIProvider.CODEX,
            b"codex-cli 0.179.0",
            result(stderr=b"Logged in using ChatGPT\r\n"),
            WorkerHealth.AVAILABLE,
        ),
        (
            CLIProvider.CODEX,
            b"codex-cli 0.179.0",
            result(stderr=b"Not logged in\n", rc=1),
            WorkerHealth.AUTH_REQUIRED,
        ),
        (
            CLIProvider.CODEX,
            b"codex-cli 0.179.0",
            result(stderr=b"error: unrecognized subcommand\n", rc=1),
            WorkerHealth.UNKNOWN,
        ),
        (
            CLIProvider.CODEX,
            b"codex-cli 0.179.0",
            result(stderr=b"API key configured - [masked]"),
            WorkerHealth.UNKNOWN,
        ),
        (
            CLIProvider.CODEX,
            b"codex-cli 0.179.0",
            result(stderr=b"Logged in using ChatGPT\n", rc=1),
            WorkerHealth.UNKNOWN,
        ),
        (
            CLIProvider.CLAUDE,
            b"2.1.353 (Claude Code)",
            result(b'{"loggedIn":true,"email":"synthetic@example.test"}'),
            WorkerHealth.AVAILABLE,
        ),
        (
            CLIProvider.CLAUDE,
            b"2.1.353 (Claude Code)",
            result(b'{"loggedIn":false}', rc=1),
            WorkerHealth.AUTH_REQUIRED,
        ),
        (
            CLIProvider.CLAUDE,
            b"2.1.353 (Claude Code)",
            result(b'{"loggedIn":false}'),
            WorkerHealth.UNKNOWN,
        ),
        (
            CLIProvider.CLAUDE,
            b"2.1.353 (Claude Code)",
            result(b'{"loggedIn":"true"}'),
            WorkerHealth.UNKNOWN,
        ),
        (
            CLIProvider.CLAUDE,
            b"2.1.353 (Claude Code)",
            result(b'{"loggedIn":true}', truncated=True),
            WorkerHealth.UNKNOWN,
        ),
        (
            CLIProvider.CLAUDE,
            b"2.1.353 (Claude Code)",
            result(rc=None, status=ProcessStatus.TIMED_OUT),
            WorkerHealth.UNAVAILABLE,
        ),
    ],
)
async def test_health_uses_only_fixed_version_and_status_commands(
    tmp_path: Path,
    provider: CLIProvider,
    version_line: bytes,
    auth: ProcessResult,
    expected: WorkerHealth,
) -> None:
    root = tmp_path / "trusted"
    placeholder(root, f"{provider.value}.cmd")
    node = placeholder(root, "node.exe")
    entry = placeholder(
        root,
        "node_modules/@openai/codex/bin/codex.js"
        if provider == CLIProvider.CODEX
        else "node_modules/@anthropic-ai/claude-code/cli.js",
    )
    calls: list[tuple[str, ...]] = []

    async def probe(
        argv: Sequence[str], *, cwd: Path, timeout: float, max_output_bytes: int
    ) -> ProcessResult:
        assert cwd.is_absolute() and cwd.is_dir() and not list(cwd.iterdir())
        assert timeout == 5 and max_output_bytes == 16_384
        calls.append(tuple(argv))
        return result(version_line) if len(calls) == 1 else auth

    health = await check_cli_health(provider, (root,), runner=probe)
    version = "0.179.0" if provider == CLIProvider.CODEX else "2.1.353"
    assert health == CLIHealth(expected, version)
    auth_args = (
        ("login", "status") if provider == CLIProvider.CODEX else ("auth", "status")
    )
    assert calls == [
        (str(node), str(entry), "--version"),
        (str(node), str(entry), *auth_args),
    ]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "failure", ["missing", "unknown_version", "spawn_error", "timeout"]
)
async def test_health_never_attempts_auth_without_a_verified_version(
    tmp_path: Path, failure: str
) -> None:
    calls = []
    if failure != "missing":
        placeholder(tmp_path, "codex.exe")

    async def probe(
        argv: Sequence[str], *, cwd: Path, timeout: float, max_output_bytes: int
    ) -> ProcessResult:
        calls.append(tuple(argv))
        if failure == "spawn_error":
            raise FileNotFoundError("Synthetic fixture error")
        if failure == "timeout":
            return result(rc=None, status=ProcessStatus.TIMED_OUT)
        return result(b"unexpected version output")

    health = await check_cli_health(CLIProvider.CODEX, (tmp_path,), runner=probe)
    assert health.version is None
    assert health.status == (
        WorkerHealth.UNKNOWN
        if failure == "unknown_version"
        else WorkerHealth.UNAVAILABLE
    )
    assert len(calls) == (0 if failure == "missing" else 1)
