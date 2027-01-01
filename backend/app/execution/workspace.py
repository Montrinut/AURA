"""Export a digest-bound file list into a fresh Windows task workspace."""

import json
import re
import shutil
import sys
from collections.abc import Iterator, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from typing import cast
from uuid import UUID

from sqlalchemy.orm import Session

from app.projects import resolve_project_directory, resolve_project_path
from app.security.paths import (
    UnsafePathError,
    resolve_under_root,
    validate_project_root,
)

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
    approved_files: tuple[ApprovedFile, ...] = ()
    propose_edit: bool = False


@contextmanager
def _open_verified_file(source: Path, *, writable: bool = False) -> Iterator[object]:
    access = win32con.GENERIC_READ
    if writable:
        access |= win32con.GENERIC_WRITE
    try:
        handle = win32file.CreateFile(
            str(source),
            access,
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

            yield handle
        finally:
            handle.Close()
    except (pywintypes.error, OSError):
        raise WorkspaceExportError(
            "An approved file could not be accessed safely."
        ) from None


def snapshot_approved_file(source: Path, relative: str, max_bytes: int) -> ApprovedFile:
    """Hash one regular source through the same guarded handle used for export."""
    with _open_verified_file(source) as handle:
        digest = _digest_file(handle, max_bytes)
    return ApprovedFile(relative, digest)


def _digest_file(handle: object, max_bytes: int | None) -> str:
    digest = sha256()
    read_size = _READ_SIZE if max_bytes is None else min(_READ_SIZE, max_bytes + 1)
    for chunk in _read_chunks(handle, read_size):
        if max_bytes is not None:
            max_bytes -= len(chunk)
            if max_bytes < 0:
                raise WorkspaceExportError("An approved file exceeds the size limit.")
        digest.update(chunk)
    return digest.hexdigest()


def _copy_verified(
    source: Path, destination: Path, expected: str, max_bytes: int | None = None
) -> str:
    with _open_verified_file(source) as handle:
        actual = _digest_file(handle, max_bytes)
        if actual != expected:
            raise WorkspaceExportError("An approved file has changed since approval.")
        win32file.SetFilePointer(handle, 0, win32file.FILE_BEGIN)
        with destination.open("xb") as output:
            for chunk in _read_chunks(handle):
                output.write(chunk)
    return actual


def _read_chunks(handle: object, read_size: int = _READ_SIZE) -> Iterator[bytes]:
    while True:
        try:
            _, contents = win32file.ReadFile(handle, read_size)
        except pywintypes.error as error:
            if error.winerror != winerror.ERROR_HANDLE_EOF:
                raise
            return
        chunk = cast(bytes, contents)
        if not chunk:
            return
        yield chunk


def read_approved_text(export: WorkspaceExport, max_bytes: int) -> str:
    """Serialize the trusted approved list after verifying each copied file."""
    if sys.platform != "win32" or len(export.approved_files) > 64:
        raise WorkspaceExportError(
            "Approved text requires Windows and at most 64 files."
        )
    files: list[dict[str, str]] = []
    remaining = max_bytes
    for entry in export.approved_files:
        try:
            path = resolve_under_root(export.directory, entry.relative_path)
        except UnsafePathError:
            raise WorkspaceExportError(
                "An approved file could not be resolved safely."
            ) from None
        remaining -= len(entry.relative_path.encode("utf-8"))
        if remaining < 0:
            raise WorkspaceExportError("Approved text exceeds the input size limit.")
        data = bytearray()
        with _open_verified_file(path) as handle:
            for chunk in _read_chunks(handle, min(_READ_SIZE, remaining + 1)):
                remaining -= len(chunk)
                if remaining < 0:
                    raise WorkspaceExportError(
                        "Approved text exceeds the input size limit."
                    )
                data.extend(chunk)
        if sha256(data).hexdigest() != entry.sha256:
            raise WorkspaceExportError("An approved file has changed since approval.")
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            raise WorkspaceExportError(
                "Approved context files must be UTF-8 text."
            ) from None
        if "\x00" in text:
            raise WorkspaceExportError("Approved context files must be UTF-8 text.")
        files.append({"path": entry.relative_path, "text": text})
    context = json.dumps({"files": files}, ensure_ascii=False)
    if len(context.encode("utf-8")) > max_bytes:
        raise WorkspaceExportError("Approved text exceeds the input size limit.")
    return context


def write_approved_copies(
    export: WorkspaceExport, replacements: dict[str, bytes], *, max_file_bytes: int
) -> None:
    """Overwrite only locked, digest-matching files in an approved edit export."""
    if sys.platform != "win32" or not export.propose_edit:
        raise WorkspaceExportError("An approved Windows edit export is required.")
    approved = {entry.relative_path: entry.sha256 for entry in export.approved_files}
    if not replacements or not replacements.keys() <= approved.keys():
        raise WorkspaceExportError("The proposed edits exceed the approved file list.")
    if any(len(data) > max_file_bytes for data in replacements.values()):
        raise WorkspaceExportError("A proposed replacement exceeds the file size limit.")
    with ExitStack() as stack:
        handles = {}
        for name in replacements:
            try:
                file = resolve_under_root(export.directory, name)
            except UnsafePathError:
                raise WorkspaceExportError("The approved copy is unavailable.") from None
            handle = stack.enter_context(_open_verified_file(file, writable=True))
            if _digest_file(handle, max_file_bytes) != approved[name]:
                raise WorkspaceExportError("An approved copy changed before staging.")
            handles[name] = handle
        try:
            for name, data in replacements.items():
                handle = handles[name]
                win32file.SetFilePointer(handle, 0, win32file.FILE_BEGIN)
                if data:
                    error, written = win32file.WriteFile(handle, data)
                    if error or written != len(data):
                        raise WorkspaceExportError("A staged edit could not be written.")
                win32file.SetEndOfFile(handle)
                win32file.SetFilePointer(handle, 0, win32file.FILE_BEGIN)
                if _digest_file(handle, max_file_bytes) != sha256(data).hexdigest():
                    raise WorkspaceExportError("A staged edit could not be verified.")
        except (pywintypes.error, OSError):
            raise WorkspaceExportError("A staged edit could not be written.") from None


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
    max_file_bytes: int | None = None,
    propose_edit: bool = False,
) -> Iterator[WorkspaceExport]:
    """Export a backend-authorized list and release the copy when its caller exits.

    Only trusted backend callers supply approvals and the configured runtime directory.
    """
    if sys.platform != "win32":
        raise WorkspaceExportError("Workspace export requires Windows path checks.")
    if not isinstance(task_id, UUID):
        raise WorkspaceExportError("The workspace requires a task UUID.")
    runtime = validate_project_root(data_dir)
    if propose_edit:
        project = resolve_project_directory(session, project_id=project_id, relative_path=".")
        if runtime.is_relative_to(project) or project.is_relative_to(runtime):
            raise WorkspaceExportError("The runtime and original project must be disjoint.")
    sources = _verified_sources(session, project_id, approved_files)
    root = runtime / "workspaces"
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
            actual = _copy_verified(source, target, entry.sha256, max_file_bytes)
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
        yield WorkspaceExport(
            destination / "files",
            destination / "manifest.json",
            tuple(entry for entry, _ in sources),
            propose_edit,
        )
    finally:
        if not retain:
            checked = validate_project_root(destination)
            if checked.parent != root:
                raise WorkspaceExportError(
                    "The task workspace is outside the runtime directory."
                )
            shutil.rmtree(checked)
