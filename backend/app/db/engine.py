"""Shared connection settings for AURA's file-backed SQLite database."""

from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from sqlite3 import Connection

from sqlalchemy import create_engine, event, false, update
from sqlalchemy.engine import URL, Engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import ConnectionPoolEntry

from app.db.models import Task

DATABASE_FILENAME = "aura.db"


@contextmanager
def sqlite_write_session(engine: Engine) -> Iterator[Session]:
    """Reserve the SQLite writer before reading state used by a write."""
    with Session(engine, expire_on_commit=False) as session, session.begin():
        # SQLite acquires the writer reservation even when no rows match.
        session.execute(update(Task).where(false()).values(state=Task.state))
        yield session


def create_sqlite_engine(database_path: Path) -> Engine:
    engine = create_engine(
        URL.create("sqlite+pysqlite", database=str(database_path.resolve())),
        connect_args={"autocommit": False},
    )

    @event.listens_for(engine, "connect")
    def configure_connection(
        connection: Connection, _record: ConnectionPoolEntry
    ) -> None:
        # SQLite requires these PRAGMAs to run outside an active transaction.
        connection.autocommit = True
        try:
            with closing(connection.cursor()) as cursor:
                cursor.execute("PRAGMA journal_mode=WAL")
                if cursor.fetchone() != ("wal",):
                    raise RuntimeError("SQLite could not enable WAL mode.")
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.execute("PRAGMA foreign_keys")
                if cursor.fetchone() != (1,):
                    raise RuntimeError(
                        "SQLite could not enable foreign key enforcement."
                    )
        finally:
            connection.autocommit = False

    return engine
