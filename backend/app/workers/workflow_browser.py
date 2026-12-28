"""Verify the built AURA UI in an isolated Edge process without a server."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

from app.security.paths import UnsafePathError, resolve_under_root
from app.workers.process_runner import ProcessStatus, run_process

_SCRIPT = (
    Path(__file__).resolve().parents[3]
    / "frontend"
    / "scripts"
    / "verify-workflow-browser.mjs"
)


def _installed_executable(variable: str, relative: str) -> Path | None:
    root = Path(os.environ.get(variable, ""))
    try:
        executable = resolve_under_root(root, relative)
        return executable if executable.is_file() else None
    except (UnsafePathError, OSError):
        return None


async def verify_browser(data_dir: Path, timeout: float) -> bool:
    node = _installed_executable("ProgramFiles", "nodejs/node.exe")
    edge_path = "Microsoft/Edge/Application/msedge.exe"
    edge = _installed_executable(
        "ProgramFiles(x86)", edge_path
    ) or _installed_executable("ProgramFiles", edge_path)
    if node is None or edge is None:
        return False
    try:
        with TemporaryDirectory(prefix="aura-browser-", dir=data_dir) as directory:
            result = await run_process(
                (str(node), str(_SCRIPT), str(edge), directory),
                cwd=Path(directory),
                timeout=min(timeout, 15),
                max_output_bytes=4096,
            )
    except (OSError, RuntimeError, ValueError):
        return False
    return (
        result.status == ProcessStatus.EXITED
        and result.returncode == 0
        and not result.truncated
        and result.stdout.strip() == b'{"check":"pairing_form_visible"}'
    )
