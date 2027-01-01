import json
import os
import sys
from collections.abc import Iterator
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.db.engine import create_sqlite_engine
from app.db.models import Base
from app.execution import workspace
from app.execution.workspace import (
    ApprovedFile,
    WorkspaceExportError,
    isolated_workspace,
)
from app.projects import register_project
from app.security.paths import UnsafePathError

pytestmark = pytest.mark.skipif(
    sys.platform != "win32", reason="Workspace export uses the Windows path guard"
)


@pytest.fixture
def project(tmp_path: Path) -> Iterator[tuple[Session, UUID, Path, Path]]:
    data = tmp_path / "runtime"
    root = tmp_path / "project"
    data.mkdir()
    root.mkdir()
    engine = create_sqlite_engine(data / "fixture.db")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as session:
            with session.begin():
                project_id = register_project(
                    session, name="Fixture", allowed_root=root
                ).id
            yield session, project_id, root, data
    finally:
        engine.dispose()


def approved(path: str, contents: bytes = b"") -> ApprovedFile:
    return ApprovedFile(path, sha256(contents).hexdigest())


def test_edit_export_rejects_runtime_nested_in_original(project) -> None:
    session, project_id, root, _ = project
    source = root / "example.txt"
    source.write_bytes(b"Original")
    nested_runtime = root / "runtime"
    nested_runtime.mkdir()
    with pytest.raises(WorkspaceExportError, match="must be disjoint"):
        with isolated_workspace(
            session, data_dir=nested_runtime, task_id=uuid4(), project_id=project_id,
            approved_files=[approved("example.txt", b"Original")], propose_edit=True,
        ):
            pytest.fail("An edit export cannot be created inside the original.")
    assert not list(nested_runtime.iterdir())
    assert source.read_bytes() == b"Original"


def test_snapshot_contains_exact_approved_bytes_and_manifest(
    project: tuple[Session, UUID, Path, Path],
) -> None:
    session, project_id, root, data = project
    (root / "src").mkdir()
    contents = b"abc" * 400_000
    (root / "src" / "readme.txt").write_bytes(contents)
    (root / "empty.txt").touch()
    (root / ".env").touch()
    (root / "unapproved.txt").touch()
    task_id = uuid4()
    scope = [approved(r"src\readme.txt", contents), approved("empty.txt")]

    with isolated_workspace(
        session,
        data_dir=data,
        task_id=task_id,
        project_id=project_id,
        approved_files=scope,
    ) as exported:
        assert exported.directory == data / "workspaces" / str(task_id) / "files"
        assert sorted(
            p.relative_to(exported.directory).as_posix()
            for p in exported.directory.rglob("*")
            if p.is_file()
        ) == ["empty.txt", "src/readme.txt"]
        assert (exported.directory / "src" / "readme.txt").read_bytes() == contents
        assert (exported.directory / "empty.txt").read_bytes() == b""
        assert json.loads(exported.manifest_path.read_text(encoding="utf-8")) == {
            "task_id": str(task_id),
            "project_id": str(project_id),
            "files": [
                {"relative_path": "src/readme.txt", "sha256": scope[0].sha256},
                {"relative_path": "empty.txt", "sha256": scope[1].sha256},
            ],
        }
    assert not exported.directory.parent.exists()
    assert list((data / "workspaces").iterdir()) == []


@pytest.mark.parametrize(
    "name",
    [
        ".env",
        r".ssh\config",
        "private.pem",
        r".git\config",
        "../outside.txt",
        "allowed.txt:alternate",
        "folder",
        "*.txt",
    ],
)
def test_blocked_and_unsafe_entries_never_reach_copy(
    project: tuple[Session, UUID, Path, Path],
    name: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session, project_id, root, data = project
    (root / "allowed.txt").touch()
    (root / ".env").touch()
    (root / "folder").mkdir()
    task_id = uuid4()

    def unexpected_copy(*args: object) -> str:
        pytest.fail("The scope must be validated before copying any file")

    monkeypatch.setattr(workspace, "_copy_verified", unexpected_copy)
    with pytest.raises((UnsafePathError, WorkspaceExportError)):
        with isolated_workspace(
            session,
            data_dir=data,
            task_id=task_id,
            project_id=project_id,
            approved_files=[approved("allowed.txt"), approved(name)],
        ):
            pytest.fail("A blocked scope was published")
    assert not (data / "workspaces").exists()


def test_declines_duplicate_windows_names(
    project: tuple[Session, UUID, Path, Path],
) -> None:
    session, project_id, root, data = project
    (root / "note.txt").touch()
    with pytest.raises(WorkspaceExportError, match="duplicate"):
        with isolated_workspace(
            session,
            data_dir=data,
            task_id=uuid4(),
            project_id=project_id,
            approved_files=[approved("note.txt"), approved("NOTE.TXT")],
        ):
            pytest.fail("Duplicate names were accepted")


def test_stale_approval_leaves_no_partial_export(
    project: tuple[Session, UUID, Path, Path],
) -> None:
    session, project_id, root, data = project
    (root / "first.txt").touch()
    (root / "changed.txt").write_bytes(b"different fixture bytes")
    with pytest.raises(WorkspaceExportError, match="changed since approval"):
        with isolated_workspace(
            session,
            data_dir=data,
            task_id=uuid4(),
            project_id=project_id,
            approved_files=[approved("first.txt"), approved("changed.txt")],
            retain=True,
        ):
            pytest.fail("Stale bytes were published")
    assert list((data / "workspaces").iterdir()) == []


def test_handle_path_mismatch_is_denied_before_reading(
    project: tuple[Session, UUID, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    session, project_id, root, data = project
    (root / "fixture.txt").touch()
    monkeypatch.setattr(
        workspace.win32file,
        "GetFinalPathNameByHandle",
        lambda *_: str(root / "other.txt"),
    )

    def unexpected_read(*args: object) -> None:
        pytest.fail("A mismatched handle must not be read")

    monkeypatch.setattr(workspace.win32file, "ReadFile", unexpected_read)
    with pytest.raises(WorkspaceExportError, match="validated path"):
        with isolated_workspace(
            session,
            data_dir=data,
            task_id=uuid4(),
            project_id=project_id,
            approved_files=[approved("fixture.txt")],
        ):
            pytest.fail("The mismatched handle was exported")
    assert list((data / "workspaces").iterdir()) == []


def test_retain_and_failed_consumer_cleanup(
    project: tuple[Session, UUID, Path, Path],
) -> None:
    session, project_id, root, data = project
    (root / "note.txt").touch()
    task_id = uuid4()
    options = {
        "data_dir": data,
        "task_id": task_id,
        "project_id": project_id,
        "approved_files": [approved("note.txt")],
    }
    with pytest.raises(RuntimeError, match="fixture consumer failed"):
        with isolated_workspace(session, **options):
            raise RuntimeError("fixture consumer failed")
    with isolated_workspace(session, **options, retain=True) as exported:
        assert (exported.directory / "note.txt").is_file()
    assert exported.manifest_path.is_file()
    with pytest.raises(WorkspaceExportError, match="without replacing"):
        with isolated_workspace(session, **options):
            pytest.fail("An existing workspace was replaced")
    assert list((data / "workspaces").iterdir()) == [exported.directory.parent]


@pytest.mark.parametrize("flagged", ["reparse", "hardlink"])
def test_open_handle_with_blocked_metadata_is_not_read(
    project: tuple[Session, UUID, Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    flagged: str,
) -> None:
    session, project_id, root, data = project
    (root / "fixture.txt").touch()
    actual_info = workspace.win32file.GetFileInformationByHandle

    def flagged_info(handle: object) -> tuple[object, ...]:
        info = list(actual_info(handle))
        if flagged == "reparse":
            info[0] = workspace.win32con.FILE_ATTRIBUTE_REPARSE_POINT
        else:
            info[7] = 2
        return tuple(info)

    def unexpected_read(*args: object) -> None:
        pytest.fail("A blocked handle must not be read")

    monkeypatch.setattr(workspace.win32file, "GetFileInformationByHandle", flagged_info)
    monkeypatch.setattr(workspace.win32file, "ReadFile", unexpected_read)
    with pytest.raises(WorkspaceExportError, match="validated path"):
        with isolated_workspace(
            session,
            data_dir=data,
            task_id=uuid4(),
            project_id=project_id,
            approved_files=[approved("fixture.txt")],
        ):
            pytest.fail("A blocked handle was exported")


def test_hardlinks_are_rejected(project: tuple[Session, UUID, Path, Path]) -> None:
    session, project_id, root, data = project
    original = root.parent / "outside.txt"
    original.touch()
    try:
        os.link(original, root / "linked.txt")
    except OSError as error:
        pytest.skip(
            f"Windows did not allow hard-link fixture creation ({error.winerror})"
        )
    with pytest.raises(UnsafePathError, match="hard links"):
        with isolated_workspace(
            session,
            data_dir=data,
            task_id=uuid4(),
            project_id=project_id,
            approved_files=[approved("linked.txt")],
        ):
            pytest.fail("A hard link was exported")
