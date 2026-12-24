"""Back up AURA's SQLite database and prune managed runtime files."""

import argparse
import re
import sqlite3
import stat
import sys
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from os import stat_result
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4

from app.config import ConfigurationError, Settings, load_settings
from app.db.engine import DATABASE_FILENAME

_BACKUP_NAME = re.compile(r"aura-\d{8}T\d{6}Z-[0-9a-f]{32}\.db")
_ROTATED_LOG = re.compile(
    r"aura(?:-[A-Za-z0-9_-]+)?\.log\.(?:[1-9][0-9]*|\d{4}-\d{2}-\d{2})"
)


class MaintenanceError(RuntimeError):
    """A maintenance operation could not finish safely."""


@dataclass(frozen=True)
class MaintenanceResult:
    backup: Path
    backups_pruned: int
    logs_pruned: int
    files_skipped: int


def _is_reparse(info: stat_result) -> bool:
    return bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _plain_file(info: stat_result) -> bool:
    return stat.S_ISREG(info.st_mode) and not _is_reparse(info) and info.st_nlink == 1


def _runtime_directory(root: Path, name: str) -> Path:
    directory = root / name
    directory.mkdir(exist_ok=True)
    info = directory.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or _is_reparse(info)
        or directory.resolve() != directory
    ):
        raise MaintenanceError(
            "A maintenance directory is not a regular runtime directory."
        )
    return directory


def _online_backup(source: Path, directory: Path, now: datetime) -> Path:
    name = f"aura-{now:%Y%m%dT%H%M%SZ}-{uuid4().hex}.db"
    destination = directory / name
    with TemporaryDirectory(prefix=".b-", dir=directory) as scratch:
        staged = Path(scratch) / "db"
        deadline = monotonic() + 120

        def check_deadline(_status: int, _remaining: int, _total: int) -> None:
            if monotonic() >= deadline:
                raise MaintenanceError("The online backup timed out.")

        with (
            closing(
                sqlite3.connect(f"{source.as_uri()}?mode=ro", uri=True, timeout=5)
            ) as original,
            closing(sqlite3.connect(staged)) as copy,
        ):
            original.backup(copy, pages=128, progress=check_deadline, sleep=0.1)
            if copy.execute("PRAGMA journal_mode=DELETE").fetchone() != ("delete",):
                raise MaintenanceError(
                    "The backup could not be prepared as a standalone file."
                )
            if copy.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise MaintenanceError("The backup did not pass SQLite verification.")
            if (
                copy.execute(
                    "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'alembic_version'"
                ).fetchone()
                is None
            ):
                raise MaintenanceError(
                    "The backup does not contain an initialized AURA database."
                )
        staged.rename(destination)
    return destination


def _prune(
    directory: Path,
    pattern: re.Pattern[str],
    cutoff: float,
    *,
    keep: Path | None = None,
) -> tuple[int, int]:
    removed = skipped = 0
    for path in directory.iterdir():
        if path == keep or not pattern.fullmatch(path.name):
            continue
        try:
            info = path.lstat()
            if _plain_file(info) and info.st_mtime < cutoff:
                path.unlink()
                removed += 1
        except FileNotFoundError:
            continue
        except PermissionError:
            skipped += 1
    return removed, skipped


def run_maintenance(settings: Settings) -> MaintenanceResult:
    root = settings.data_dir
    source = root / DATABASE_FILENAME
    try:
        if not _plain_file(source.lstat()):
            raise MaintenanceError("The AURA database must be a regular runtime file.")
    except FileNotFoundError:
        raise MaintenanceError(
            "The AURA database is missing. Run the migrations first."
        ) from None

    now = datetime.now(UTC)
    policy = settings.maintenance
    backups = _runtime_directory(root, "backups")
    logs = _runtime_directory(root, "logs")
    backup = _online_backup(source, backups, now)
    backups_pruned, backups_skipped = _prune(
        backups,
        _BACKUP_NAME,
        (now - timedelta(days=policy.backup_retention_days)).timestamp(),
        keep=backup,
    )
    logs_pruned, logs_skipped = _prune(
        logs,
        _ROTATED_LOG,
        (now - timedelta(days=policy.log_retention_days)).timestamp(),
    )
    return MaintenanceResult(
        backup, backups_pruned, logs_pruned, backups_skipped + logs_skipped
    )


def main(argv: Sequence[str] = ()) -> None:
    parser = argparse.ArgumentParser(
        description="Back up the local AURA database and prune expired managed files.",
        allow_abbrev=False,
    )
    parser.parse_args(argv)
    try:
        result = run_maintenance(load_settings(allow_non_loopback=True))
    except (ConfigurationError, MaintenanceError) as error:
        parser.exit(1, f"AURA maintenance failed: {error}\n")
    except (OSError, sqlite3.Error):
        parser.exit(1, "AURA maintenance failed while accessing runtime storage.\n")
    print(
        f"Created {result.backup.name}. Pruned {result.backups_pruned} backups and "
        f"{result.logs_pruned} logs. Inaccessible files skipped: {result.files_skipped}."
    )
    if result.files_skipped:
        parser.exit(1)


if __name__ == "__main__":
    main(sys.argv[1:])
