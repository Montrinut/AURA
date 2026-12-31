"""Authenticated REST endpoints for the mock task lifecycle."""

import json
from collections.abc import Callable, Coroutine
from datetime import datetime
from typing import Annotated, Any, Literal, cast
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.routing import APIRoute
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, StringConstraints
from starlette.types import Message

from app.api.auth import API_PREFIX
from app.execution.queue import (
    ApprovalModeConflictError,
    ProjectUnavailableError,
    TaskQueue,
)
from app.execution.state_machine import InvalidTransitionError, TaskState
from app.security.policy import WORKFLOW_WORKER
from app.workers.local_tools import LOCAL_TOOL_WORKER

router = APIRouter(prefix=f"{API_PREFIX}/tasks")
TASK_BODY_LIMIT = 128 * 1024


class _TaskCreationRoute(APIRoute):
    """Enforce the byte limit before FastAPI buffers and parses the body."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handle = super().get_route_handler()

        async def bounded(request: Request) -> Response:
            def too_large() -> HTTPException:
                return HTTPException(
                    status_code=413, detail="Task request body exceeds 128 KiB."
                )

            declared = request.headers.get("content-length", "").strip()
            if declared.isascii() and declared.isdecimal():
                digits = declared.lstrip("0")
                limit = str(TASK_BODY_LIMIT)
                if len(digits) > len(limit) or (
                    len(digits) == len(limit) and digits > limit
                ):
                    raise too_large()

            remaining = TASK_BODY_LIMIT

            async def receive() -> Message:
                nonlocal remaining
                message = await request.receive()
                if message["type"] == "http.request":
                    remaining -= len(message.get("body", b""))
                    if remaining < 0:
                        raise too_large()
                return message

            return await handle(Request(request.scope, receive))

        return bounded


class CreateTask(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)
    ] = Field(validation_alias=AliasChoices("message", "goal"))
    idempotency_key: Annotated[
        str, StringConstraints(min_length=1, max_length=128, pattern=r"\S")
    ]
    project_id: UUID | None = None
    worker: Literal["auto", "mock"] = "auto"
    require_approval: bool = False


class TaskAccepted(BaseModel):
    task_id: UUID


class TaskStatus(TaskAccepted):
    state: TaskState


class TaskSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    goal: str
    state: TaskState
    project_id: UUID | None
    conversation_id: UUID | None
    requested_worker: str
    priority: int
    created_at: datetime
    deadline: datetime | None


class WorkflowStepDetail(BaseModel):
    ordinal: int
    tool: str | None
    state: TaskState
    depends_on: list[int]
    started: bool
    evidence: dict[str, object]


class TaskDetail(TaskSummary):
    result: dict[str, object] | None
    steps: list[WorkflowStepDetail] = Field(default_factory=list)


def _step_evidence(raw: str | None) -> dict[str, object]:
    if raw is None or len(raw) > 1024:
        return {}
    try:
        parsed = json.loads(raw)
    except (ValueError, RecursionError):
        return {}
    if not isinstance(parsed, dict):
        return {}
    return {
        key: value for key, value in parsed.items()
        if (
            (key == "verified" and type(value) is bool)
            or (key in {"entries", "controls"} and type(value) is int and 0 <= value <= 100)
            or (key in {"check", "effect", "error"} and isinstance(value, str)
                and len(value) <= 64 and value.replace("_", "").isalnum())
        )
    }


def _queue(request: Request) -> TaskQueue:
    return cast(TaskQueue, request.app.state.queue)


def create_task(body: CreateTask, request: Request, response: Response) -> TaskAccepted:
    try:
        task = _queue(request).enqueue(
            goal=body.message,
            idempotency_key=body.idempotency_key,
            project_id=body.project_id,
            prepare_mock=True,
            require_approval=body.require_approval,
        )
    except ProjectUnavailableError:
        raise HTTPException(
            status_code=404, detail="The project is unavailable."
        ) from None
    except ApprovalModeConflictError:
        raise HTTPException(
            status_code=409, detail="The existing task uses a different approval mode."
        ) from None
    response.headers["Cache-Control"] = "no-store"
    return TaskAccepted(task_id=task.id)


router.add_api_route(
    "",
    create_task,
    methods=["POST"],
    status_code=202,
    route_class_override=_TaskCreationRoute,
)


@router.get("")
def list_tasks(
    request: Request,
    response: Response,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
) -> list[TaskSummary]:
    response.headers["Cache-Control"] = "no-store"
    return [
        TaskSummary.model_validate(task)
        for task in _queue(request).list_tasks(limit=limit, offset=offset)
    ]


@router.get("/{task_id}")
def read_task(task_id: UUID, request: Request, response: Response) -> TaskDetail:
    queue = _queue(request)
    try:
        task, result = queue.detail(task_id)
    except LookupError:
        raise HTTPException(
            status_code=404, detail="The task does not exist."
        ) from None
    response.headers["Cache-Control"] = "no-store"
    steps = []
    if task.requested_worker in {LOCAL_TOOL_WORKER, WORKFLOW_WORKER}:
        steps = [
            WorkflowStepDetail(
                ordinal=step.ordinal, tool=step.tool, state=TaskState(step.state),
                depends_on=step.depends_on, started=started,
                evidence=_step_evidence(step.handoff_summary),
            )
            for step, started in queue.workflow_steps(task_id)
        ]
    return TaskDetail(**TaskSummary.model_validate(task).model_dump(), result=result, steps=steps)


@router.post("/{task_id}/cancel", status_code=202)
def cancel_task(task_id: UUID, request: Request, response: Response) -> TaskStatus:
    try:
        task = _queue(request).request_cancel(task_id)
    except LookupError:
        raise HTTPException(
            status_code=404, detail="The task does not exist."
        ) from None
    except InvalidTransitionError:
        raise HTTPException(
            status_code=409, detail="The task has already ended."
        ) from None
    response.headers["Cache-Control"] = "no-store"
    return TaskStatus(task_id=task.id, state=TaskState(task.state))
