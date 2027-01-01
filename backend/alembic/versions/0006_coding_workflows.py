"""Persist independently approved coding workflow roles."""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "coding_workflows",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("request_key", sa.String(128), nullable=False, unique=True),
        sa.Column("request_fingerprint", sa.String(64), nullable=False),
        sa.Column(
            "reviewer_id",
            sa.Uuid(),
            sa.ForeignKey("tasks.id"),
            nullable=False,
            unique=True,
        ),
        sa.Column("implementer_id", sa.Uuid(), sa.ForeignKey("tasks.id"), unique=True),
        sa.Column("verifier_id", sa.Uuid(), sa.ForeignKey("tasks.id"), unique=True),
        sa.Column("implementation_scope", sa.JSON(), nullable=False),
        sa.Column("stop_reason", sa.String(64)),
    )


def downgrade() -> None:
    op.drop_table("coding_workflows")
