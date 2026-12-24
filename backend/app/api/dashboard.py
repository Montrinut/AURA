"""Read-only dashboard projections for paired AURA sessions."""

import asyncio
from typing import Literal, cast
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.api.auth import API_PREFIX
from app.config import Settings
from app.db.models import Project
from app.tools.system_status import SystemStatus, get_system_status
from app.workers.base import WorkerHealth
from app.workers.ollama import OllamaClient

router = APIRouter(prefix=API_PREFIX)


class WorkerSnapshot(BaseModel):
    id: str
    availability: WorkerHealth
    mock: bool = False
    quota: Literal["unknown"] = "unknown"


class WorkspaceSnapshot(BaseModel):
    id: UUID
    name: str


class SettingsSnapshot(BaseModel):
    model: str
    workspaces: list[WorkspaceSnapshot]
    cli_health: dict[str, WorkerHealth]


@router.get("/system/metrics")
def metrics(response: Response) -> SystemStatus | None:
    response.headers["Cache-Control"] = "no-store"
    try:
        return get_system_status()
    except OSError:
        return None


@router.get("/workers")
async def workers(request: Request, response: Response) -> list[WorkerSnapshot]:
    response.headers["Cache-Control"] = "no-store"
    ollama = cast(OllamaClient, request.app.state.ollama)
    dispatch = cast(asyncio.Task[None] | None, request.app.state.dispatch_task)
    registered = (
        WorkerHealth.AVAILABLE
        if dispatch is not None and not dispatch.done()
        else WorkerHealth.UNAVAILABLE
    )
    return [
        WorkerSnapshot(id="ollama", availability=await ollama.model_health()),
        WorkerSnapshot(id="local_tools", availability=registered),
        WorkerSnapshot(id="mock", availability=registered, mock=True),
        WorkerSnapshot(id="codex", availability=WorkerHealth.DISABLED),
        WorkerSnapshot(id="claude", availability=WorkerHealth.DISABLED),
    ]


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
    )
