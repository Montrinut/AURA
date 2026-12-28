"""List direct children of a guarded project directory without opening files."""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from uuid import UUID

from sqlalchemy.orm import Session

from app.projects import resolve_project_directory
from app.security.paths import UnsafePathError, resolve_under_root

_MAX_ENTRIES = 100


@dataclass(frozen=True)
class ProjectEntry:
    name: str
    kind: Literal["file", "directory"]


@dataclass(frozen=True)
class ProjectFiles:
    entries: tuple[ProjectEntry, ...]
    truncated: bool


def list_project_files(
    session: Session, project_id: UUID, relative_path: str, *,
    expected_directory: Path | None = None,
) -> ProjectFiles:
    directory = resolve_project_directory(
        session, project_id=project_id, relative_path=relative_path
    )
    if expected_directory is not None and directory != expected_directory:
        raise UnsafePathError("The approved project directory changed.")
    entries: list[ProjectEntry] = []
    truncated = False
    with os.scandir(directory) as children:
        for child in children:
            try:
                path = resolve_under_root(directory, child.name)
            except UnsafePathError:
                continue
            if len(entries) == _MAX_ENTRIES:
                truncated = True
                break
            entries.append(
                ProjectEntry(
                    path.name,
                    "directory" if child.is_dir(follow_symlinks=False) else "file",
                )
            )
    entries.sort(key=lambda entry: (entry.name.casefold(), entry.name))
    return ProjectFiles(tuple(entries), truncated)
