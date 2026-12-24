import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import MaintenanceSettings, Settings, load_settings
from app.db.engine import DATABASE_FILENAME
from app.maintenance import MaintenanceError, run_maintenance


def initialize(connection: sqlite3.Connection) -> None:
    assert connection.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
    connection.execute("CREATE TABLE alembic_version (version_num TEXT NOT NULL)")
    connection.execute("INSERT INTO alembic_version VALUES ('fixture')")
    connection.execute("CREATE TABLE records (value TEXT)")
    connection.execute("INSERT INTO records VALUES ('committed')")
    connection.commit()


def age(path: Path, days: int) -> None:
    timestamp = (datetime.now(UTC) - timedelta(days=days)).timestamp()
    os.utime(path, (timestamp, timestamp))


def test_backup_captures_committed_wal_as_a_standalone_database(tmp_path: Path) -> None:
    source = tmp_path / DATABASE_FILENAME
    with closing(sqlite3.connect(source)) as live:
        initialize(live)
        assert source.with_name(source.name + "-wal").stat().st_size > 0
        live.execute("INSERT INTO records VALUES ('uncommitted')")
        result = run_maintenance(Settings(data_dir=tmp_path))
        assert live.execute("SELECT count(*) FROM records").fetchone() == (2,)
        assert result.backup.parent == tmp_path / "backups"
        assert list(result.backup.parent.iterdir()) == [result.backup]

    with closing(
        sqlite3.connect(f"{result.backup.as_uri()}?mode=ro", uri=True)
    ) as copy:
        assert copy.execute("PRAGMA quick_check").fetchall() == [("ok",)]
        assert copy.execute("PRAGMA journal_mode").fetchone() == ("delete",)
        assert copy.execute("SELECT * FROM records").fetchall() == [("committed",)]


def test_prunes_only_expired_managed_files(tmp_path: Path) -> None:
    with closing(sqlite3.connect(tmp_path / DATABASE_FILENAME)) as live:
        initialize(live)
    settings = Settings(
        data_dir=tmp_path,
        maintenance=MaintenanceSettings(backup_retention_days=7, log_retention_days=2),
    )
    expired_backup = run_maintenance(settings).backup
    kept_backup = run_maintenance(settings).backup
    age(expired_backup, 8)
    age(kept_backup, 5)
    logs = tmp_path / "logs"
    oldest = logs / "aura-worker.log.2026-12-01"
    other = expired_backup.parent / "unmanaged.db"
    nested = logs / "archive"
    nested.mkdir()
    preserved_logs = [
        logs / "aura.log",
        logs / "different-app.log.1",
        logs / "aura.log.1",
        nested / "aura.log.2",
    ]
    for file in [oldest, other, *preserved_logs]:
        file.touch()
        age(file, 1 if file.name == "aura.log.1" else 8)
    result = run_maintenance(settings)
    assert (result.backups_pruned, result.logs_pruned, result.files_skipped) == (
        1,
        1,
        0,
    )
    assert not expired_backup.exists() and not oldest.exists()
    assert all(
        file.exists() for file in [kept_backup, result.backup, other, *preserved_logs]
    )


def test_uninitialized_database_neither_publishes_nor_prunes(tmp_path: Path) -> None:
    with closing(sqlite3.connect(tmp_path / DATABASE_FILENAME)) as live:
        live.execute("CREATE TABLE unrelated (value TEXT)")
    backups = tmp_path / "backups"
    backups.mkdir()
    old = backups / ("aura-20260101T000000Z-" + "a" * 32 + ".db")
    old.touch()
    age(old, 60)
    with pytest.raises(MaintenanceError, match="initialized AURA database"):
        run_maintenance(Settings(data_dir=tmp_path))
    assert list(backups.iterdir()) == [old]


def test_missing_database_is_not_created(tmp_path: Path) -> None:
    with pytest.raises(MaintenanceError, match="database is missing"):
        run_maintenance(Settings(data_dir=tmp_path))
    assert not list(tmp_path.iterdir())


def test_loads_validated_retention_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("AURA_DATA_DIR", raising=False)
    monkeypatch.delenv("AURA_HOST", raising=False)
    monkeypatch.delenv("AURA_PORT", raising=False)
    folder = tmp_path / "AURA"
    folder.mkdir()
    (folder / "config.toml").write_text(
        "[maintenance]\nbackup_retention_days = 14\nlog_retention_days = 5\n",
        encoding="utf-8",
    )
    assert load_settings().maintenance == MaintenanceSettings(
        backup_retention_days=14, log_retention_days=5
    )
    with pytest.raises(ValidationError):
        MaintenanceSettings(log_retention_days=0)
