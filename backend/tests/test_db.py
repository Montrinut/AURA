from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import inspect
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError, StatementError
from sqlalchemy.orm import Session

from app.db.engine import DATABASE_FILENAME, create_sqlite_engine
from app.db.models import Conversation, Message, SessionRecord, Task, TaskEvent

TABLES = {
    "approvals",
    "artifacts",
    "audit_logs",
    "change_checkpoints",
    "coding_workflows",
    "conversations",
    "messages",
    "project_facts",
    "projects",
    "sessions",
    "task_events",
    "task_steps",
    "tasks",
    "telemetry",
    "worker_status",
}


@pytest.fixture
def migrated_db(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[Engine, Config]]:
    data_dir = tmp_path / "data storage"
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "profile"))
    monkeypatch.setenv("AURA_DATA_DIR", str(data_dir))
    monkeypatch.delenv("AURA_HOST", raising=False)
    monkeypatch.delenv("AURA_PORT", raising=False)
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))

    command.upgrade(config, "head")
    database_path = data_dir / DATABASE_FILENAME
    assert database_path.is_file()
    engine = create_sqlite_engine(database_path)
    try:
        yield engine, config
    finally:
        engine.dispose()


def test_baseline_creates_all_tables_and_indexes(
    migrated_db: tuple[Engine, Config],
) -> None:
    engine, config = migrated_db
    schema = inspect(engine)
    assert set(schema.get_table_names()) == TABLES | {"alembic_version"}
    assert ["state"] in [index["column_names"] for index in schema.get_indexes("tasks")]
    assert ["task_id", "id"] in [
        index["column_names"] for index in schema.get_indexes("task_events")
    ]
    assert {column["name"] for column in schema.get_columns("sessions")} == {
        "id",
        "token_hash",
        "created_at",
        "expires_at",
        "revoked_at",
    }
    with engine.connect() as connection:
        applied_revision = connection.exec_driver_sql(
            "SELECT version_num FROM alembic_version"
        ).scalar_one()
    assert applied_revision == ScriptDirectory.from_config(config).get_current_head()
    command.check(config)


def test_connections_enable_wal_and_enforce_foreign_keys(
    migrated_db: tuple[Engine, Config],
) -> None:
    engine, _ = migrated_db
    with engine.connect() as first, engine.connect() as second:
        for connection in (first, second):
            assert (
                connection.exec_driver_sql("PRAGMA journal_mode").scalar_one() == "wal"
            )
            assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
            with pytest.raises(IntegrityError, match="FOREIGN KEY"):
                connection.exec_driver_sql(
                    "INSERT INTO messages (id, conversation_id, role, content) VALUES (?, ?, ?, ?)",
                    (uuid4().hex, uuid4().hex, "user", "fixture message"),
                )
            connection.rollback()


def test_models_round_trip_uuids_and_utc_timestamps(
    migrated_db: tuple[Engine, Config],
) -> None:
    engine, _ = migrated_db
    local_expiry = datetime(2026, 12, 20, 18, 0, tzinfo=timezone(timedelta(hours=7)))
    with Session(engine) as session, session.begin():
        conversation = Conversation(title="Fixture")
        session.add(conversation)
        session.flush()
        session.add(
            Message(conversation_id=conversation.id, role="user", content="Fixture")
        )
        record = SessionRecord(token_hash="f" * 64, expires_at=local_expiry)
        session.add(record)
        session.flush()
        record_id = record.id

    with Session(engine) as session:
        stored = session.get_one(SessionRecord, record_id)
        assert isinstance(stored.id, UUID)
        assert stored.created_at.tzinfo is UTC
        assert stored.expires_at == datetime(2026, 12, 20, 11, 0, tzinfo=UTC)
        assert stored.expires_at.tzinfo is UTC


def test_naive_timestamps_are_rejected(migrated_db: tuple[Engine, Config]) -> None:
    engine, _ = migrated_db
    record = SessionRecord(token_hash="f" * 64, expires_at=datetime(2026, 12, 20))
    with (
        Session(engine) as session,
        pytest.raises(StatementError, match="require a timezone"),
    ):
        session.add(record)
        session.flush()


def test_sse_event_ids_are_not_reused_after_deletion(
    migrated_db: tuple[Engine, Config],
) -> None:
    engine, _ = migrated_db
    with Session(engine) as session, session.begin():
        task = Task(goal="Fixture", state="QUEUED")
        session.add(task)
        session.flush()
        task_id = task.id
        event = TaskEvent(task_id=task_id, type="task.created")
        session.add(event)
        session.flush()
        first_id = event.id

    with Session(engine) as session, session.begin():
        session.delete(session.get_one(TaskEvent, first_id))

    with Session(engine) as session, session.begin():
        event = TaskEvent(
            task_id=task_id, type="task.updated", payload_json={"state": "READY"}
        )
        session.add(event)
        session.flush()
        assert event.id > first_id


def test_baseline_can_downgrade_and_reapply(migrated_db: tuple[Engine, Config]) -> None:
    engine, config = migrated_db
    with Session(engine) as session, session.begin():
        task = Task(goal="Fixture", state="QUEUED")
        session.add(task)
        session.flush()
        session.add(TaskEvent(task_id=task.id, type="task.created"))

    command.downgrade(config, "base")
    assert set(inspect(engine).get_table_names()) == {"alembic_version"}
    command.upgrade(config, "head")
    assert set(inspect(engine).get_table_names()) == TABLES | {"alembic_version"}
