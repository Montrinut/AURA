"""Persist rolling conversation context, idempotent turns, and local tool names."""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column("summary", sa.Text(), nullable=False, server_default=sa.text("''")),
    )
    op.add_column(
        "messages", sa.Column("idempotency_key", sa.String(128), nullable=True)
    )
    op.add_column(
        "messages", sa.Column("request_fingerprint", sa.String(64), nullable=True)
    )
    op.add_column("messages", sa.Column("response_json", sa.JSON(), nullable=True))
    op.create_index(
        "ux_messages_conversation_request",
        "messages",
        ["conversation_id", "idempotency_key"],
        unique=True,
    )
    op.add_column("task_steps", sa.Column("tool", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("task_steps", "tool")
    op.drop_index("ux_messages_conversation_request", table_name="messages")
    op.drop_column("messages", "response_json")
    op.drop_column("messages", "request_fingerprint")
    op.drop_column("messages", "idempotency_key")
    op.drop_column("conversations", "summary")
