"""Run migrations against the same SQLite database used by AURA."""

from typing import Literal

from alembic import context

from app.config import load_settings
from app.db.engine import DATABASE_FILENAME, create_sqlite_engine
from app.db.models import Base, UTCDateTime


def render_item(
    kind: str, item: object, _autogen_context: object
) -> str | Literal[False]:
    if kind == "type" and isinstance(item, UTCDateTime):
        return "sa.DateTime()"
    return False


def run_migrations() -> None:
    options = {
        "target_metadata": Base.metadata,
        "render_item": render_item,
        "compare_server_default": True,
        "transactional_ddl": True,
    }
    if context.is_offline_mode():
        context.configure(dialect_name="sqlite", literal_binds=True, **options)
        with context.begin_transaction():
            context.run_migrations()
        return

    database_path = load_settings().data_dir / DATABASE_FILENAME
    database_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_sqlite_engine(database_path)
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, **options)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


run_migrations()
