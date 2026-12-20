import os
import stat
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.db.engine import create_sqlite_engine
from app.db.models import Base, Project
from app.projects import ProjectUnavailableError, register_project, resolve_project_path
from app.security.paths import (
    UnsafePathError,
    resolve_under_root,
    validate_project_root,
)

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows path policy")


@pytest.fixture
def project_root(tmp_path: Path) -> Path:
    root = tmp_path / "Test Project"
    (root / "src").mkdir(parents=True)
    (root / "src" / "main.py").touch()
    return root


@pytest.fixture
def registry(tmp_path: Path) -> Iterator[Session]:
    engine = create_sqlite_engine(tmp_path / "registry.db")
    try:
        Base.metadata.create_all(engine, tables=[Project.__table__])
        with Session(engine) as session:
            yield session
    finally:
        engine.dispose()


@pytest.mark.parametrize("relative", ["src/main.py", r"SRC\MAIN.PY", r"src\main.py"])
def test_resolves_safe_path(project_root: Path, relative: str) -> None:
    actual = resolve_under_root(project_root, relative)
    assert actual == (project_root / "src" / "main.py").resolve()


def test_resolves_directory(project_root: Path) -> None:
    assert resolve_under_root(project_root, "src") == (project_root / "src").resolve()


@pytest.mark.parametrize(
    "relative",
    [
        "",
        ".",
        "..",
        r"..\sibling\file.txt",
        "src/../src/main.py",
        r"src\.\main.py",
        r"\src\main.py",
        r"C:src\main.py",
        r"C:\src\main.py",
        r"\\server\share\main.py",
        "//server/share/main.py",
        r"\\?\C:\src\main.py",
        r"\\.\C:\src\main.py",
        "src/main.py:stream",
        r"src\main.py::$DATA",
        "src/main.py.",
        "src/main.py ",
        r"src\\main.py",
        "src/NUL.txt",
        "src/CON .txt",
        "src/COM¹.log",
        "src/lpt9",
        "src/PROGRA~1/file.txt",
        "src/FILE~1.TXT",
        "src/foo\x00bar.py",
        ".ENV",
        "src/.Env.example",
        "src/server.PEM",
        "src/key.KEY",
        "src/ID_ed25519.PUB",
        ".CoDeX/settings.toml",
        ".Claude/auth.json",
        "src/.SSH/config",
        "src/.aws/credentials",
        "src/credentials/config.json",
    ],
)
def test_rejects_unsafe_syntax_without_filesystem_access(
    project_root: Path, relative: str
) -> None:
    with patch("app.security.paths._inspect_path") as inspect_path:
        with pytest.raises(UnsafePathError):
            resolve_under_root(project_root, relative)
        inspect_path.assert_not_called()


def test_rejects_nonexistent_path(project_root: Path) -> None:
    with pytest.raises(UnsafePathError, match="exist"):
        resolve_under_root(project_root, "src/missing.py")


@pytest.mark.parametrize(
    "root", [r"\\server\share\project", r"\\?\C:\project", r"C:project", r"C:\project\..\other"]
)
def test_rejects_invalid_registered_roots(root: str) -> None:
    with patch("app.security.paths._inspect_path") as inspect_path:
        with pytest.raises(UnsafePathError):
            validate_project_root(root)
        inspect_path.assert_not_called()


def test_rejects_file_as_registered_root(project_root: Path) -> None:
    with pytest.raises(UnsafePathError, match="directory"):
        validate_project_root(project_root / "src" / "main.py")


def test_registry_uses_saved_root_for_project_id(
    registry: Session, project_root: Path, tmp_path: Path
) -> None:
    other_root = tmp_path / "Other Project"
    (other_root / "src").mkdir(parents=True)
    (other_root / "src" / "main.py").touch()
    first = register_project(registry, name="first", allowed_root=project_root)
    second = register_project(registry, name="second", allowed_root=other_root)
    first_id, second_id = first.id, second.id
    registry.commit()
    registry.expunge_all()

    for project_id, expected in [(first_id, project_root), (second_id, other_root)]:
        actual = resolve_project_path(registry, project_id=project_id, relative_path="src/main.py")
        assert actual == (expected / "src" / "main.py").resolve()
    with pytest.raises(UnsafePathError):
        resolve_project_path(
            registry, project_id=first_id, relative_path=str(other_root / "src" / "main.py")
        )


def test_registry_rejects_inactive_and_unknown_projects(
    registry: Session, project_root: Path
) -> None:
    project = register_project(registry, name="inactive", allowed_root=project_root)
    project.active = False
    registry.commit()

    for invalid_id in (project.id, uuid4()):
        with pytest.raises(ProjectUnavailableError):
            resolve_project_path(registry, project_id=invalid_id, relative_path="src/main.py")


@pytest.mark.parametrize("target_inside_root", [False, True], ids=["outside", "inside"])
def test_rejects_real_junction(
    project_root: Path, tmp_path: Path, target_inside_root: bool
) -> None:
    target = project_root / "src" if target_inside_root else tmp_path / "outside"
    target.mkdir(exist_ok=True)
    (target / "fixture.txt").touch()
    link = project_root / "junction"
    result = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "try { New-Item -ItemType Junction -Path $env:AURA_TEST_JUNCTION "
            "-Target $env:AURA_TEST_JUNCTION_TARGET -ErrorAction Stop | Out-Null } "
            "catch { $exception = $_.Exception; "
            "if (($exception.HResult -band 65535) -in @(1, 5, 50, 1314) "
            "-or $exception.NativeErrorCode -in @(1, 5, 50, 1314) "
            "-or $_.CategoryInfo.Category -in "
            "@('PermissionDenied', 'SecurityError', 'NotImplemented', 'NotSupported')) "
            "{ exit 10 }; Write-Error $_; exit 11 }",
        ],
        env={**os.environ, "AURA_TEST_JUNCTION": str(link), "AURA_TEST_JUNCTION_TARGET": str(target)},
        capture_output=True,
        text=True,
        timeout=15,
        shell=False,
        check=False,
    )
    if result.returncode == 10:
        pytest.skip("Windows denied junction creation or the volume does not support it")
    assert result.returncode == 0, result.stderr
    assert link.is_junction()
    try:
        with pytest.raises(UnsafePathError, match="Reparse"):
            validate_project_root(link)
        with pytest.raises(UnsafePathError, match="Reparse"):
            resolve_under_root(project_root, "junction/fixture.txt")
    finally:
        link.rmdir()


def test_rejects_real_symlink(project_root: Path) -> None:
    link = project_root / "linked.py"
    try:
        link.symlink_to(project_root / "src" / "main.py")
    except OSError as error:
        if error.winerror in {1, 5, 50, 1314}:
            pytest.skip(f"Windows could not create a symbolic link (error {error.winerror})")
        raise

    with pytest.raises(UnsafePathError, match="Reparse"):
        resolve_under_root(project_root, "linked.py")


def test_rejects_symlink_metadata(project_root: Path) -> None:
    original_lstat = Path.lstat
    link = project_root / "linked.py"

    def lstat(path: Path) -> os.stat_result | SimpleNamespace:
        if path == link:
            return SimpleNamespace(st_mode=stat.S_IFLNK)
        return original_lstat(path)

    with patch.object(Path, "lstat", autospec=True, side_effect=lstat):
        with pytest.raises(UnsafePathError, match="Reparse"):
            resolve_under_root(project_root, "linked.py")


def test_rejects_file_with_multiple_hard_links(project_root: Path, tmp_path: Path) -> None:
    original = tmp_path / "outside.txt"
    original.touch()
    try:
        os.link(original, project_root / "linked.txt")
    except OSError as error:
        if error.winerror in {1, 5, 50, 1314}:
            pytest.skip(f"Windows could not create a hard link (error {error.winerror})")
        raise

    with pytest.raises(UnsafePathError, match="hard links"):
        resolve_under_root(project_root, "linked.txt")
