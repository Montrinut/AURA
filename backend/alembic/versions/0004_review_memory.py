"""Add project facts and task-scoped review handoff summaries."""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "project_facts",
        sa.Column(
            "project_id", sa.Uuid(), sa.ForeignKey("projects.id"), primary_key=True
        ),
        sa.Column("name", sa.String(64), primary_key=True),
        sa.Column("value", sa.Text(), nullable=False),
    )
    op.add_column("tasks", sa.Column("review_facts", sa.JSON(), nullable=True))
    op.add_column("task_steps", sa.Column("handoff_summary", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("task_steps", "handoff_summary")
    op.drop_column("tasks", "review_facts")
    op.drop_table("project_facts")
