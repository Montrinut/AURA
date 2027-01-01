"""SQLAlchemy models for the AURA baseline schema."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    DateTime,
    Float,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator


class UTCDateTime(TypeDecorator[datetime]):
    """Store UTC as a naive SQLite timestamp and restore its UTC timezone on read."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(
        self, value: datetime | None, dialect: Dialect
    ) -> datetime | None:
        if value is None:
            return None
        if value.utcoffset() is None:
            raise ValueError("Database timestamps require a timezone.")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(
        self, value: datetime | None, dialect: Dialect
    ) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC)


class Base(DeclarativeBase):
    type_annotation_map = {datetime: UTCDateTime()}


class UUIDPrimaryKey:
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)


class Conversation(UUIDPrimaryKey, Base):
    __tablename__ = "conversations"

    title: Mapped[str]
    summary: Mapped[str] = mapped_column(Text, default="", server_default=text("''"))
    created_at: Mapped[datetime] = mapped_column(
        server_default=func.current_timestamp()
    )
    updated_at: Mapped[datetime] = mapped_column(
        server_default=func.current_timestamp(), onupdate=func.current_timestamp()
    )


class Message(UUIDPrimaryKey, Base):
    __tablename__ = "messages"
    __table_args__ = (
        Index(
            "ux_messages_conversation_request",
            "conversation_id",
            "idempotency_key",
            unique=True,
        ),
    )

    conversation_id: Mapped[UUID] = mapped_column(ForeignKey("conversations.id"))
    role: Mapped[str]
    content: Mapped[str] = mapped_column(Text)
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    request_fingerprint: Mapped[str | None] = mapped_column(String(64))
    response_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        server_default=func.current_timestamp()
    )


class Project(UUIDPrimaryKey, Base):
    __tablename__ = "projects"

    name: Mapped[str]
    allowed_root: Mapped[str] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(
        server_default=func.current_timestamp()
    )


class ProjectFact(Base):
    __tablename__ = "project_facts"

    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id"), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class Task(UUIDPrimaryKey, Base):
    __tablename__ = "tasks"
    __table_args__ = (
        Index("ix_tasks_state", "state"),
        Index("ux_tasks_idempotency_key", "idempotency_key", unique=True),
        Index("ux_tasks_lease_pool", "lease_pool", unique=True),
    )

    conversation_id: Mapped[UUID | None] = mapped_column(ForeignKey("conversations.id"))
    project_id: Mapped[UUID | None] = mapped_column(ForeignKey("projects.id"))
    goal: Mapped[str] = mapped_column(Text)
    requested_worker: Mapped[str] = mapped_column(default="auto")
    state: Mapped[str]
    priority: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(
        server_default=func.current_timestamp()
    )
    deadline: Mapped[datetime | None]
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    lease_id: Mapped[UUID | None]
    lease_pool: Mapped[str | None] = mapped_column(String(5))
    lease_expires_at: Mapped[datetime | None]
    review_facts: Mapped[dict[str, str] | None] = mapped_column(JSON)


class TaskStep(UUIDPrimaryKey, Base):
    __tablename__ = "task_steps"
    __table_args__ = (
        UniqueConstraint("task_id", "ordinal", name="uq_task_steps_task_ordinal"),
    )

    task_id: Mapped[UUID] = mapped_column(ForeignKey("tasks.id"))
    ordinal: Mapped[int]
    worker: Mapped[str]
    tool: Mapped[str | None]
    instruction: Mapped[str] = mapped_column(Text)
    depends_on: Mapped[list[int]] = mapped_column(JSON, default=list)
    state: Mapped[str]
    attempts: Mapped[int] = mapped_column(default=0)
    handoff_summary: Mapped[str | None] = mapped_column(Text)


class ChangeCheckpoint(UUIDPrimaryKey, Base):
    __tablename__ = "change_checkpoints"

    task_id: Mapped[UUID] = mapped_column(ForeignKey("tasks.id"))
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"))
    project_root: Mapped[str] = mapped_column(Text)
    state: Mapped[str]
    baseline: Mapped[dict[str, str]] = mapped_column(JSON)
    proposal: Mapped[dict[str, str] | None] = mapped_column(JSON)


class CodingWorkflow(UUIDPrimaryKey, Base):
    __tablename__ = "coding_workflows"

    request_key: Mapped[str] = mapped_column(String(128), unique=True)
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    reviewer_id: Mapped[UUID] = mapped_column(ForeignKey("tasks.id"), unique=True)
    implementer_id: Mapped[UUID | None] = mapped_column(ForeignKey("tasks.id"), unique=True)
    verifier_id: Mapped[UUID | None] = mapped_column(ForeignKey("tasks.id"), unique=True)
    implementation_scope: Mapped[dict[str, Any]] = mapped_column(JSON)
    stop_reason: Mapped[str | None] = mapped_column(String(64))


class TaskEvent(Base):
    __tablename__ = "task_events"
    __table_args__ = (
        Index("ix_task_events_task_id_id", "task_id", "id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[UUID] = mapped_column(ForeignKey("tasks.id"))
    step_id: Mapped[UUID | None] = mapped_column(ForeignKey("task_steps.id"))
    type: Mapped[str]
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    ts: Mapped[datetime] = mapped_column(server_default=func.current_timestamp())


class Approval(UUIDPrimaryKey, Base):
    __tablename__ = "approvals"

    task_id: Mapped[UUID] = mapped_column(ForeignKey("tasks.id"))
    scope_hash: Mapped[str] = mapped_column(String(64))
    scope_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    status: Mapped[str]
    expires_at: Mapped[datetime]
    decided_at: Mapped[datetime | None]


class Artifact(UUIDPrimaryKey, Base):
    __tablename__ = "artifacts"

    task_id: Mapped[UUID] = mapped_column(ForeignKey("tasks.id"))
    kind: Mapped[str]
    path: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        server_default=func.current_timestamp()
    )


class WorkerStatus(UUIDPrimaryKey, Base):
    __tablename__ = "worker_status"

    worker: Mapped[str] = mapped_column(unique=True)
    available: Mapped[bool]
    observed_at: Mapped[datetime] = mapped_column(
        server_default=func.current_timestamp()
    )
    limit_state: Mapped[str]
    error_code: Mapped[str | None]


class Telemetry(UUIDPrimaryKey, Base):
    __tablename__ = "telemetry"

    ts: Mapped[datetime] = mapped_column(server_default=func.current_timestamp())
    cpu_pct: Mapped[float] = mapped_column(Float)
    ram_pct: Mapped[float] = mapped_column(Float)
    vram_used_mb: Mapped[int | None]
    vram_total_mb: Mapped[int | None]


class AuditLog(UUIDPrimaryKey, Base):
    __tablename__ = "audit_logs"

    action: Mapped[str]
    actor: Mapped[str]
    task_id: Mapped[UUID | None] = mapped_column(ForeignKey("tasks.id"))
    outcome: Mapped[str]
    ts: Mapped[datetime] = mapped_column(server_default=func.current_timestamp())


class SessionRecord(UUIDPrimaryKey, Base):
    __tablename__ = "sessions"

    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(
        server_default=func.current_timestamp()
    )
    expires_at: Mapped[datetime]
    revoked_at: Mapped[datetime | None]
