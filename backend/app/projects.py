"""Manage registered project roots and resolve paths by project ID."""

from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Project
from app.security.paths import (
    UnsafePathError,
    resolve_under_root,
    validate_project_root,
)


class ProjectUnavailableError(LookupError):
    """The registry contains no active project for the specified ID."""


def register_project(
    session: Session, *, name: str, allowed_root: str | Path
) -> Project:
    """Register a root supplied by the trusted operator within the caller's transaction."""
    project = Project(
        name=name, allowed_root=str(validate_project_root(allowed_root)), active=True
    )
    session.add(project)
    session.flush()
    return project


def _active_project_root(session: Session, project_id: UUID) -> str:
    """Resolve a project-relative path using the active root stored for the ID."""
    root = session.scalar(
        select(Project.allowed_root).where(
            Project.id == project_id, Project.active.is_(True)
        )
    )
    if root is None:
        raise ProjectUnavailableError("The requested project is unavailable.")
    return root


def resolve_project_path(
    session: Session, *, project_id: UUID, relative_path: str
) -> Path:
    return resolve_under_root(_active_project_root(session, project_id), relative_path)


def resolve_project_directory(
    session: Session, *, project_id: UUID, relative_path: str
) -> Path:
    """Resolve a listing scope, with '.' explicitly denoting the registered root."""
    root = _active_project_root(session, project_id)
    if relative_path == ".":
        return validate_project_root(root)
    directory = resolve_under_root(root, relative_path)
    if not directory.is_dir():
        raise UnsafePathError("The listing scope must be a directory.")
    return directory
