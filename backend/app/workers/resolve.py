"""Resolve trusted Windows CLI paths and interpret bounded local health probes."""

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Protocol

from app.security.paths import (
    UnsafePathError,
    resolve_under_root,
    validate_project_root,
)
from app.workers.base import WorkerHealth
from app.workers.process_runner import ProcessResult, ProcessStatus, run_process


class CLIProvider(StrEnum):
    CODEX = "codex"
    CLAUDE = "claude"


@dataclass(frozen=True)
class CLIHealth:
    status: WorkerHealth
    version: str | None = None


class ProbeRunner(Protocol):
    async def __call__(
        self, argv: Sequence[str], *, cwd: Path, timeout: float, max_output_bytes: int
    ) -> ProcessResult: ...


_ENTRY_POINTS = {
    CLIProvider.CODEX: ("node_modules/@openai/codex/bin/codex.js",),
    CLIProvider.CLAUDE: (
        "node_modules/@anthropic-ai/claude-code/cli-wrapper.cjs",
        "node_modules/@anthropic-ai/claude-code/cli.js",
    ),
}
_AUTH_ARGS = {
    CLIProvider.CODEX: ("login", "status"),
    CLIProvider.CLAUDE: ("auth", "status"),
}
_VERSION = r"([0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9.-]+)?)"
_VERSION_LINES = {
    CLIProvider.CODEX: re.compile(rf"codex-cli {_VERSION}"),
    CLIProvider.CLAUDE: re.compile(rf"{_VERSION} \(Claude Code\)"),
}
_PROBE_TIMEOUT = 5.0
_PROBE_OUTPUT_BYTES = 16 * 1024


def _regular_file(root: Path, relative: str) -> Path | None:
    try:
        path = resolve_under_root(root, relative)
        if path.is_file():
            return path
    except (UnsafePathError, OSError):
        pass
    return None


def resolve_cli(
    provider: CLIProvider, trusted_roots: Sequence[Path]
) -> tuple[str, ...] | None:
    """Resolve at the trusted host boundary. Do not search PATH or read shims."""
    roots: list[Path] = []
    for candidate in trusted_roots:
        try:
            roots.append(validate_project_root(candidate))
        except (UnsafePathError, OSError):
            continue

    for root in roots:
        executable = _regular_file(root, f"{provider.value}.exe")
        if executable is not None:
            return (str(executable),)

    node = next(
        (
            path
            for root in roots
            if (path := _regular_file(root, "node.exe")) is not None
        ),
        None,
    )
    if node is None:
        return None
    for root in roots:
        if _regular_file(root, f"{provider.value}.cmd") is None:
            continue
        for entry in _ENTRY_POINTS[provider]:
            executable = _regular_file(root, entry)
            if executable is not None:
                return str(node), str(executable)
    return None


def _version(provider: CLIProvider, result: ProcessResult) -> str | None:
    for line in (
        (result.stdout + b"\n" + result.stderr)
        .decode("utf-8", errors="replace")
        .splitlines()
    ):
        if found := _VERSION_LINES[provider].fullmatch(line.strip()):
            return found.group(1)
    return None


def _auth_status(provider: CLIProvider, result: ProcessResult) -> WorkerHealth:
    if provider == CLIProvider.CLAUDE:
        try:
            status = json.loads(result.stdout)
        except (ValueError, RecursionError):
            return WorkerHealth.UNKNOWN
        if isinstance(status, dict):
            if status.get("loggedIn") is True and result.returncode == 0:
                return WorkerHealth.AVAILABLE
            if status.get("loggedIn") is False and result.returncode == 1:
                return WorkerHealth.AUTH_REQUIRED
        return WorkerHealth.UNKNOWN

    lines = set(
        (result.stdout + b"\n" + result.stderr)
        .decode("utf-8", errors="replace")
        .splitlines()
    )
    if (
        result.returncode == 0
        and "Logged in using ChatGPT" in lines
        and "Not logged in" not in lines
    ):
        return WorkerHealth.AVAILABLE
    if (
        result.returncode == 1
        and "Not logged in" in lines
        and "Logged in using ChatGPT" not in lines
    ):
        return WorkerHealth.AUTH_REQUIRED
    return WorkerHealth.UNKNOWN


async def check_cli_health(
    provider: CLIProvider,
    trusted_roots: Sequence[Path],
    *,
    runner: ProbeRunner = run_process,
) -> CLIHealth:
    """Read CLI version and reported sign-in state without exposing probe output."""
    argv = resolve_cli(provider, trusted_roots)
    if argv is None:
        return CLIHealth(WorkerHealth.UNAVAILABLE)
    version = None
    try:
        with TemporaryDirectory(prefix="aura-cli-health-") as temporary:
            cwd = Path(temporary).resolve()
            release = await runner(
                (*argv, "--version"),
                cwd=cwd,
                timeout=_PROBE_TIMEOUT,
                max_output_bytes=_PROBE_OUTPUT_BYTES,
            )
            if release.status == ProcessStatus.TIMED_OUT or (
                release.status == ProcessStatus.EXITED and release.returncode != 0
            ):
                return CLIHealth(WorkerHealth.UNAVAILABLE)
            if release.status != ProcessStatus.EXITED or release.truncated:
                return CLIHealth(WorkerHealth.UNKNOWN)
            version = _version(provider, release)
            if version is None:
                return CLIHealth(WorkerHealth.UNKNOWN)
            auth = await runner(
                (*argv, *_AUTH_ARGS[provider]),
                cwd=cwd,
                timeout=_PROBE_TIMEOUT,
                max_output_bytes=_PROBE_OUTPUT_BYTES,
            )
    except OSError:
        return CLIHealth(WorkerHealth.UNAVAILABLE, version)
    except Exception:
        # The runner can fail before a CLI produces status. Avoid exposing details.
        return CLIHealth(WorkerHealth.UNKNOWN, version)

    if auth.status == ProcessStatus.TIMED_OUT:
        return CLIHealth(WorkerHealth.UNAVAILABLE, version)
    if auth.status != ProcessStatus.EXITED or auth.truncated:
        return CLIHealth(WorkerHealth.UNKNOWN, version)
    return CLIHealth(_auth_status(provider, auth), version)
