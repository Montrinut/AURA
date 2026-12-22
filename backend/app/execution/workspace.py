"""Export a digest-bound file list into a fresh Windows task workspace."""

import json
import re
import shutil
import sys
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from typing import cast
from uuid import UUID

from sqlalchemy.orm import Session

from app.projects import resolve_project_path
from app.security.paths import validate_project_root

if sys.platform == "win32":
    import pywintypes  # type: ignore[import-untyped]
    import win32con  # type: ignore[import-untyped]
    import win32file  # type: ignore[import-untyped]
    import winerror  # type: ignore[import-untyped]

_DIGEST = re.compile(r"[0-9a-f]{64}")
_VCS_METADATA = frozenset({".git", ".hg", ".svn"})
_OPEN_REPARSE_POINT = 0x00200000
_READ_SIZE = 1024 * 1024


class WorkspaceExportError(RuntimeError):
    """The approved snapshot could not be published safely."""


@dataclass(frozen=True)
class ApprovedFile:
    relative_path: str
    sha256: str


@dataclass(frozen=True)
class WorkspaceExport:
    directory: Path
    manifest_path: Path


def _copy_verified(source: Path, destination: Path, expected: str) -> str:
    try:
        handle = win32file.CreateFile(
            str(source),
            win32con.GENERIC_READ,
            win32con.FILE_SHARE_READ,
            None,
            win32con.OPEN_EXISTING,
            _OPEN_REPARSE_POINT,
            None,
        )
        try:
            info = win32file.GetFileInformationByHandle(handle)
            flags, links = info[0], info[7]
            actual_path = win32file.GetFinalPathNameByHandle(handle, 0)
            if (
                flags
                & (
                    win32con.FILE_ATTRIBUTE_REPARSE_POINT
                    | win32con.FILE_ATTRIBUTE_DIRECTORY
                )
                or links != 1
                or Path(actual_path.removeprefix("\\\\?\\")) != source
            ):
                raise WorkspaceExportError(
                    "An approved file is no longer at its validated path."
                )

            digest = sha256()
            for chunk in _read_chunks(handle):
                digest.update(chunk)
            actual = digest.hexdigest()
            if actual != expected:
                raise WorkspaceExportError(
                    "An approved file has changed since approval."
                )

            win32file.SetFilePointer(handle, 0, win32con.FILE_BEGIN)
            with destination.open("xb") as output:
                for chunk in _read_chunks(handle):
                    output.write(chunk)
        finally:
            handle.Close()
    except (pywintypes.error, OSError):
        raise WorkspaceExportError(
            "An approved file could not be copied safely."
        ) from None

    return actual


def _read_chunks(handle: object) -> Iterator[bytes]:
    while True:
        try:
            _, contents = win32file.ReadFile(handle, _READ_SIZE)
        except pywintypes.error as error:
            if error.winerror != winerror.ERROR_HANDLE_EOF:
                raise
            return
        chunk = cast(bytes, contents)
        if not chunk:
            return
        yield chunk


def _verified_sources(
    session: Session, project_id: UUID, approved_files: Sequence[ApprovedFile]
) -> list[tuple[ApprovedFile, Path]]:
    sources: list[tuple[ApprovedFile, Path]] = []
    seen: set[str] = set()
    for entry in approved_files:
        relative = PureWindowsPath(entry.relative_path)
        if not _DIGEST.fullmatch(entry.sha256):
            raise WorkspaceExportError("An approved file requires a SHA-256 digest.")
        if any(part.casefold() in _VCS_METADATA for part in relative.parts):
            raise WorkspaceExportError(
                "Repository control data is excluded from export."
            )
        name = relative.as_posix()
        key = name.casefold()
        if key in seen:
            raise WorkspaceExportError(
                "The approved file list contains a duplicate path."
            )
        seen.add(key)
        source = resolve_project_path(
            session, project_id=project_id, relative_path=entry.relative_path
        )
        if not source.is_file():
            raise WorkspaceExportError(
                "Only individually approved regular files can be exported."
            )
        sources.append((ApprovedFile(name, entry.sha256), source))
    return sources


@contextmanager
def isolated_workspace(
    session: Session,
    *,
    data_dir: Path,
    task_id: UUID,
    project_id: UUID,
    approved_files: Sequence[ApprovedFile],
    retain: bool = False,
) -> Iterator[WorkspaceExport]:
    """Export a backend-authorized list and release the copy when its caller exits.

    Only trusted backend callers supply approvals and the configured runtime directory.
    """
    if sys.platform != "win32":
        raise WorkspaceExportError("Workspace export requires Windows path checks.")
    if not isinstance(task_id, UUID):
        raise WorkspaceExportError("The workspace requires a task UUID.")
    sources = _verified_sources(session, project_id, approved_files)
    root = validate_project_root(data_dir) / "workspaces"
    root.mkdir(exist_ok=True)
    root = validate_project_root(root)
    destination = root / str(task_id)
    with TemporaryDirectory(prefix=".export-", dir=root) as temporary:
        staging = validate_project_root(Path(temporary))
        payload = staging / "files"
        payload.mkdir()
        manifest = []
        for entry, source in sources:
            target = payload / entry.relative_path
            target.parent.mkdir(parents=True, exist_ok=True)
            actual = _copy_verified(source, target, entry.sha256)
            manifest.append(asdict(ApprovedFile(entry.relative_path, actual)))
        (staging / "manifest.json").write_text(
            json.dumps(
                {
                    "task_id": str(task_id),
                    "project_id": str(project_id),
                    "files": manifest,
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        try:
            staging.rename(destination)
        except OSError:
            raise WorkspaceExportError(
                "The task workspace could not be published without replacing an existing path."
            ) from None

    try:
        yield WorkspaceExport(destination / "files", destination / "manifest.json")
    finally:
        if not retain:
            checked = validate_project_root(destination)
            if checked.parent != root:
                raise WorkspaceExportError(
                    "The task workspace is outside the runtime directory."
                )
            shutil.rmtree(checked)
