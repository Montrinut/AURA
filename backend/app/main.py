"""FastAPI application and local development entry point."""

import argparse
import asyncio
import sys
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from sqlalchemy import inspect
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from app.agents.orchestrator import ChatOrchestrator
from app.agents.planner import Planner
from app.api.approvals import router as approvals_router
from app.api.auth import enforce_api_auth
from app.api.auth import router as auth_router
from app.api.chat import router as chat_router
from app.api.checkpoints import router as checkpoints_router
from app.api.coding_workflows import router as coding_workflows_router
from app.api.dashboard import router as dashboard_router
from app.api.desktop import router as desktop_router
from app.api.events import router as events_router
from app.api.pwa import router as pwa_router
from app.api.tasks import router as tasks_router
from app.config import ConfigurationError, Settings, load_settings
from app.db.engine import DATABASE_FILENAME, create_sqlite_engine
from app.execution.checkpoints import CheckpointService
from app.execution.coding_workflow import CodingWorkflows
from app.execution.dispatcher import Dispatcher
from app.execution.queue import TaskQueue
from app.monitoring.gpu_slot import GpuSlot
from app.monitoring.monitor import Monitor
from app.routing.live import LiveRouting
from app.security.approvals import ApprovalService
from app.security.auth import PAIRING_SECONDS, AuthService
from app.tools.registry import ToolRegistry
from app.workers.base import Worker
from app.workers.chat_review import ChatReviewWorkspace
from app.workers.checkpoint import CheckpointWorker
from app.workers.claude import ClaudeWorker
from app.workers.codex import CodexWorker
from app.workers.explorer import ExplorerWorker
from app.workers.local_tools import LocalToolWorker
from app.workers.mock import MockWorker
from app.workers.ollama import OllamaClient
from app.workers.terminal import ProjectTerminalWorker
from app.workers.workflow import VerifiedWorkflowWorker


def _require_auth_database(path: Path, engine: Engine) -> None:
    try:
        if path.is_file() and inspect(engine).has_table("sessions"):
            return
    except SQLAlchemyError:
        raise ConfigurationError("Could not open AURA session storage.") from None
    raise ConfigurationError("Run alembic upgrade head before using AURA sessions.")


def create_app(settings: Settings | None = None, *, show_pairing_code: bool = False) -> FastAPI:
    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        startup_settings = settings if settings is not None else load_settings()
        try:
            startup_settings.data_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            raise ConfigurationError("Could not create the AURA data directory.") from None
        application.state.settings = startup_settings
        database_path = startup_settings.data_dir / DATABASE_FILENAME
        engine = create_sqlite_engine(database_path)
        application.state.engine = engine
        stop = asyncio.Event()
        dispatch_task: asyncio.Task[None] | None = None
        monitor_task: asyncio.Task[None] | None = None
        ollama: OllamaClient | None = None
        try:
            queue = TaskQueue(engine)
            database_exists = database_path.is_file()
            if database_exists:
                try:
                    queue.recover_interrupted()
                except SQLAlchemyError:
                    raise ConfigurationError(
                        "Could not recover the task queue. Check the database and run alembic upgrade head."
                    ) from None
            application.state.queue = queue
            application.state.auth = AuthService(engine)
            approvals = ApprovalService(engine)
            application.state.approvals = approvals
            checkpoints = CheckpointService(engine, approvals, startup_settings.data_dir) if sys.platform == "win32" else None
            application.state.checkpoints = checkpoints
            tools = ToolRegistry(engine, approvals, startup_settings.mcp)
            application.state.tools = tools
            gpu_slot = GpuSlot()
            ollama = OllamaClient(startup_settings.ollama, gpu_slot)
            application.state.gpu_slot = gpu_slot
            application.state.ollama = ollama
            planner = Planner(ollama)
            application.state.planner = planner
            cloud_workers: list[Worker] = []
            cli = startup_settings.cli_workers
            for roots, adapter, provider in (
                (cli.codex_roots, CodexWorker, "codex"),
                (cli.claude_roots, ClaudeWorker, "claude"),
            ):
                if roots and database_exists:
                    workspace = ChatReviewWorkspace(
                        engine, startup_settings.data_dir, approvals, provider
                    )
                    cloud_workers.append(adapter(
                        roots, workspace, input_only=True,
                        record_proposal=checkpoints.capture_cli_proposal if checkpoints else None,
                    ))
            enabled_workers = frozenset(worker.name for worker in cloud_workers)
            monitor = Monitor(
                startup_settings.monitoring.interval_seconds,
                ollama_health=ollama.model_health,
                dispatcher_running=lambda: dispatch_task is not None and not dispatch_task.done(),
                cloud_workers=enabled_workers,
            )
            application.state.monitor = monitor
            coding_workflows = CodingWorkflows(engine, enabled_workers) if checkpoints and database_exists else None
            application.state.coding_workflows = coding_workflows
            application.state.chat_cli_workers = enabled_workers
            application.state.chat = ChatOrchestrator(
                engine,
                planner,
                tools,
                data_dir=startup_settings.data_dir,
                cloud_workers=enabled_workers,
                routing=LiveRouting(monitor, gpu_slot, startup_settings.routing),
            )
            if show_pairing_code and sys.stdout.isatty():
                _require_auth_database(database_path, engine)
                code = application.state.auth.start_pairing()
                print(f"AURA pairing code (expires in {PAIRING_SECONDS // 60} minutes): {code}", flush=True)
            if database_exists:
                explorer = ExplorerWorker(engine, approvals)
                dispatcher = Dispatcher(
                    queue, MockWorker(), local_tools=LocalToolWorker(engine, tools),
                    checkpoint=CheckpointWorker(checkpoints) if checkpoints else None,
                    coding_workflows=coding_workflows,
                    project_terminal=ProjectTerminalWorker(engine, startup_settings.data_dir, approvals),
                    cloud_workers=cloud_workers,
                    explorer=explorer,
                    workflow=VerifiedWorkflowWorker(
                        engine, startup_settings.data_dir, tools, approvals, explorer
                    ),
                )
                application.state.dispatcher = dispatcher
                dispatch_task = asyncio.create_task(
                    dispatcher.run(stop), name="aura-dispatcher"
                )
            application.state.dispatch_task = dispatch_task
            monitor_task = asyncio.create_task(monitor.run(stop), name="aura-monitor")
            yield
        finally:
            stop.set()
            try:
                if dispatch_task is not None:
                    await dispatch_task
            finally:
                try:
                    if monitor_task is not None:
                        await monitor_task
                finally:
                    try:
                        if ollama is not None:
                            await ollama.aclose()
                    finally:
                        engine.dispose()

    application = FastAPI(openapi_url=None, lifespan=lifespan)
    application.middleware("http")(enforce_api_auth)
    application.include_router(auth_router)
    application.include_router(approvals_router)
    application.include_router(tasks_router)
    application.include_router(checkpoints_router)
    application.include_router(coding_workflows_router)
    application.include_router(events_router)
    application.include_router(chat_router)
    application.include_router(dashboard_router)
    application.include_router(desktop_router)
    application.include_router(pwa_router)

    @application.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return application


app = create_app()


def main(argv: Sequence[str] = ()) -> None:
    parser = argparse.ArgumentParser(description="Start the AURA backend.", allow_abbrev=False)
    parser.add_argument(
        "--allow-non-loopback",
        action="store_true",
        help="Permit a configured non-loopback IP address for this run.",
    )
    parser.add_argument(
        "--revoke-sessions",
        action="store_true",
        help="Revoke all active sessions in the configured database and exit.",
    )
    args = parser.parse_args(argv)
    try:
        settings = load_settings(allow_non_loopback=args.allow_non_loopback)
    except ConfigurationError as error:
        parser.error(str(error))

    if args.revoke_sessions:
        database_path = settings.data_dir / DATABASE_FILENAME
        engine = create_sqlite_engine(database_path)
        try:
            _require_auth_database(database_path, engine)
            AuthService(engine).revoke_all()
        except ConfigurationError as error:
            parser.error(str(error))
        except SQLAlchemyError:
            parser.error("Could not revoke AURA sessions.")
        finally:
            engine.dispose()
        print("AURA sessions revoked.")
        return

    uvicorn.run(
        create_app(settings, show_pairing_code=True),
        host=settings.host,
        port=settings.port,
        proxy_headers=True,
        forwarded_allow_ips="127.0.0.1,::1",
        access_log=False,
    )


if __name__ == "__main__":
    main(sys.argv[1:])
