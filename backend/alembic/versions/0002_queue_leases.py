"""Add persistent task idempotency keys and worker leases."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tasks", sa.Column("idempotency_key", sa.String(128), nullable=True))
    op.add_column("tasks", sa.Column("lease_id", sa.Uuid(), nullable=True))
    op.add_column("tasks", sa.Column("lease_pool", sa.String(5), nullable=True))
    op.add_column("tasks", sa.Column("lease_expires_at", sa.DateTime(), nullable=True))
    op.create_index(
        "ux_tasks_idempotency_key", "tasks", ["idempotency_key"], unique=True
    )
    op.create_index("ux_tasks_lease_pool", "tasks", ["lease_pool"], unique=True)


def downgrade() -> None:
    op.drop_index("ux_tasks_lease_pool", table_name="tasks")
    op.drop_index("ux_tasks_idempotency_key", table_name="tasks")
    op.drop_column("tasks", "lease_expires_at")
    op.drop_column("tasks", "lease_pool")
    op.drop_column("tasks", "lease_id")
    op.drop_column("tasks", "idempotency_key")
