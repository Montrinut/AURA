"""Read-only dashboard projections for paired AURA sessions."""

from typing import cast
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.api.auth import API_PREFIX
from app.config import Settings
from app.db.models import Project
from app.monitoring.monitor import Monitor, WorkerSignal
from app.tools.system_status import SystemStatus
from app.workers.base import WorkerHealth

router = APIRouter(prefix=API_PREFIX)


class WorkspaceSnapshot(BaseModel):
    id: UUID
    name: str


class SettingsSnapshot(BaseModel):
    model: str
    workspaces: list[WorkspaceSnapshot]
    cli_health: dict[str, WorkerHealth]
    chat_cli_workers: list[str]


@router.get("/system/metrics")
async def metrics(request: Request, response: Response) -> SystemStatus | None:
    response.headers["Cache-Control"] = "no-store"
    monitor = cast(Monitor, request.app.state.monitor)
    return (await monitor.read()).system


@router.get("/workers")
async def workers(request: Request, response: Response) -> tuple[WorkerSignal, ...]:
    response.headers["Cache-Control"] = "no-store"
    monitor = cast(Monitor, request.app.state.monitor)
    return (await monitor.read()).workers


@router.get("/settings")
def dashboard_settings(request: Request, response: Response) -> SettingsSnapshot:
    response.headers["Cache-Control"] = "no-store"
    settings = cast(Settings, request.app.state.settings)
    engine = cast(Engine, request.app.state.engine)
    with Session(engine) as session:
        rows = session.execute(
            select(Project.id, Project.name)
            .where(Project.active.is_(True))
            .order_by(Project.name, Project.id)
        )
        workspaces = [
            WorkspaceSnapshot(id=project_id, name=name) for project_id, name in rows
        ]
    return SettingsSnapshot(
        model=settings.ollama.model,
        workspaces=workspaces,
        cli_health={"codex": WorkerHealth.UNKNOWN, "claude": WorkerHealth.UNKNOWN},
        chat_cli_workers=sorted(request.app.state.chat_cli_workers),
    )
