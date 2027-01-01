"""Serve the compiled PWA with an isolated test database and a fake model."""

import asyncio
import json
import os
import socket
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

import uvicorn
from alembic import command
from alembic.config import Config
from sqlalchemy.orm import Session

from app.config import load_settings
from app.db.engine import DATABASE_FILENAME, create_sqlite_engine
from app.db.models import ChangeCheckpoint, Project, Task, TaskEvent
from app.main import create_app
from app.monitoring import monitor
from app.tools import registry
from app.tools.downloads_controls import DownloadsControls
from app.tools.system_status import SystemStatus
from app.workers.base import WorkerHealth
from app.workers.ollama import ChatMessage, OllamaClient

PROJECT_ID = UUID("28a70f11-207c-42e2-8bec-b40a8154ca31")


def seed_edit_proposals(session: Session, project_root: Path) -> None:
    project_root.mkdir()
    project = Project(name="PWA checkpoint fixture", active=True, allowed_root=str(project_root))
    session.add(project)
    session.flush()
    (project_root / "untouched.txt").write_bytes(b"Keep this file\n")
    for name, goal, revised in (
        ("good.py", "E2E valid edit proposal", "value = 2\n"),
        ("bad.py", "E2E invalid edit proposal", "value = (\n"),
    ):
        original = "value = 1\n"
        (project_root / name).write_bytes(original.encode())
        now = datetime.now(UTC)
        task = Task(project_id=project.id, goal=goal, requested_worker="codex", state="SUCCEEDED", created_at=now)
        session.add(task)
        session.flush()
        checkpoint = ChangeCheckpoint(
            task_id=task.id, project_id=project.id, project_root=str(project_root),
            baseline={name: original}, proposal={name: revised}, state="previewed",
        )
        session.add(checkpoint)
        session.flush()
        session.add(TaskEvent(
            task_id=task.id, type="task.updated", ts=now,
            payload_json={"task_id": str(task.id), "state": "SUCCEEDED", "result": {
                "status": "succeeded", "summary": "Synthetic edit proposal", "mock": True,
                "details": {"mode": "propose_edit", "checkpoint_id": str(checkpoint.id)},
            }},
        ))


async def reply_from_fixture(
    _client: OllamaClient, messages: Sequence[ChatMessage], **_options: object
) -> str:
    prompt = messages[-1]["content"]
    replies = {
        "สวัสดี AURA": "สวัสดีครับจาก AURA",
        "Hello AURA": "Hello from AURA",
    }
    return json.dumps({"reply": replies[prompt]})


async def serve(scratch: Path) -> None:
    runtime = scratch / "runtime"
    profile = scratch / "profile"
    runtime.mkdir()
    profile.mkdir()
    os.environ.update(
        LOCALAPPDATA=str(profile),
        AURA_DATA_DIR=str(runtime),
        AURA_HOST="127.0.0.1",
        AURA_PORT="8000",
    )
    settings = load_settings()
    command.upgrade(Config("alembic.ini"), "head")
    project_root = scratch / "project"
    project_root.mkdir()
    (project_root / "fixture.txt").write_text("Synthetic file.", encoding="utf-8")
    engine = create_sqlite_engine(settings.data_dir / DATABASE_FILENAME)
    try:
        with Session(engine) as session, session.begin():
            session.add(Project(
                id=PROJECT_ID, name="PWA workflow fixture", active=True,
                allowed_root=str(project_root),
            ))
            seed_edit_proposals(session, scratch / "checkpoint-project")
    finally:
        engine.dispose()
    app = create_app(settings)
    with (
        socket.socket() as listener,
        patch.object(OllamaClient, "chat", reply_from_fixture),
        patch.object(OllamaClient, "model_health", return_value=WorkerHealth.AVAILABLE),
        patch.object(monitor, "get_system_status", return_value=SystemStatus(20, 16 * 1024**3, 8 * 1024**3, None)),
        patch.object(registry, "read_downloads_controls", return_value=DownloadsControls("not_found")),
    ):
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(
            uvicorn.Config(app, log_level="warning", access_log=False)
        )
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(15):
                while not server.started:
                    if task.done():
                        await task
                        raise RuntimeError("The E2E API stopped during startup.")
                    await asyncio.sleep(0.025)
            print(
                json.dumps(
                    {
                        "port": listener.getsockname()[1],
                        "pairingCode": app.state.auth.start_pairing(),
                    }
                ),
                flush=True,
            )
            await task
        finally:
            server.should_exit = True
            await task


if __name__ == "__main__":
    if len(sys.argv) != 2 or not Path(sys.argv[1]).is_absolute():
        raise SystemExit(
            "Pass a fresh temporary directory from the Playwright fixture."
        )
    asyncio.run(serve(Path(sys.argv[1])))
