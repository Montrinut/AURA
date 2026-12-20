"""Validate existing Windows paths before handing them to a project tool."""

import os
import re
import stat
from pathlib import Path, PureWindowsPath

_DRIVE = re.compile(r"[A-Za-z]:")
_SHORT_ALIAS = re.compile(r"[^.]{1,6}~[0-9]+(?:\.[^.]{1,3})?")
_INVALID_CHARACTERS = frozenset('<>:"|?*')
_CREDENTIAL_NAMES = frozenset(
    {
        ".aws",
        ".azure",
        ".claude",
        ".codex",
        ".docker",
        ".git-credentials",
        ".gnupg",
        ".kube",
        ".netrc",
        "_netrc",
        ".npmrc",
        ".pypirc",
        ".ssh",
        "credentials",
        "credentials.json",
        "gcloud",
    }
)


class UnsafePathError(ValueError):
    """The requested path is outside the allowed Windows path policy."""


def _checked_components(path: str) -> tuple[str, ...]:
    components = tuple(path.replace("/", "\\").split("\\"))
    for component in components:
        if not component or component in {".", ".."}:
            raise UnsafePathError("Use explicit nonempty path components.")
        if component.endswith((" ", ".")) or any(
            char in _INVALID_CHARACTERS or ord(char) < 32 for char in component
        ):
            raise UnsafePathError("The path uses an unsupported Windows name.")
        if PureWindowsPath(component).is_reserved() or _SHORT_ALIAS.fullmatch(component):
            raise UnsafePathError("Device names and short aliases are forbidden.")

        name = component.casefold()
        if (
            name in _CREDENTIAL_NAMES
            or name.startswith((".env", "id_"))
            or name.endswith((".pem", ".key"))
        ):
            raise UnsafePathError("The path is excluded by the credential policy.")
    return components


def _absolute_parts(path: str) -> tuple[Path, tuple[str, ...]]:
    drive, separator, remainder = path.replace("/", "\\").partition("\\")
    if not separator or not _DRIVE.fullmatch(drive):
        raise UnsafePathError("The project root must use an absolute Windows drive path.")
    if len(remainder) > 1:
        remainder = remainder.removesuffix("\\")
    parts = _checked_components(remainder) if remainder else ()
    return Path(drive + "\\"), parts


def _inspect_path(path: Path) -> os.stat_result:
    try:
        info = path.lstat()
    except OSError:
        raise UnsafePathError("The path must exist and be accessible.") from None
    if stat.S_ISLNK(info.st_mode) or (
        info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise UnsafePathError("Reparse points are forbidden.")
    if stat.S_ISREG(info.st_mode):
        if info.st_nlink > 1:
            raise UnsafePathError("Files with multiple hard links are forbidden.")
    elif not stat.S_ISDIR(info.st_mode):
        raise UnsafePathError("Only regular files and directories are allowed.")
    return info


def _resolve_checked(base: Path, components: tuple[str, ...]) -> tuple[Path, os.stat_result]:
    candidate = base
    info = _inspect_path(candidate)
    for component in components:
        candidate /= component
        info = _inspect_path(candidate)
    try:
        resolved = candidate.resolve(strict=True)
    except (OSError, RuntimeError):
        raise UnsafePathError("The path could not be resolved.") from None
    _absolute_parts(str(resolved))
    if resolved != candidate:
        raise UnsafePathError("The path must use its canonical Windows name.")
    return resolved, info


def validate_project_root(root: str | Path) -> Path:
    """Return the canonical form of a directory selected by a trusted operator."""
    if os.name != "nt":
        raise UnsafePathError("Project path validation requires Windows.")
    anchor, components = _absolute_parts(os.fspath(root))
    resolved, info = _resolve_checked(anchor, components)
    if not stat.S_ISDIR(info.st_mode):
        raise UnsafePathError("The project root must be a directory.")
    return resolved


def resolve_under_root(root: str | Path, relative_path: str) -> Path:
    """Check an existing relative path against the registered root at lookup time."""
    components = _checked_components(relative_path)
    canonical_root = validate_project_root(root)
    resolved, _ = _resolve_checked(canonical_root, components)
    if not resolved.is_relative_to(canonical_root):
        raise UnsafePathError("The path is outside the registered project.")
    return resolved
