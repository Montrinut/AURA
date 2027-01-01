"""Authenticated conversation and message endpoints."""

from datetime import datetime
from typing import Annotated, Literal, cast
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.agents.orchestrator import (
    ChatOrchestrator,
    ChatProjectUnavailableError,
    ChatRequestConflictError,
    ChatWorker,
    ConversationNotFoundError,
    TurnRequest,
    TurnResult,
)
from app.api.auth import API_PREFIX
from app.db.models import Message
from app.routing.live import RouteEvidence
from app.security.policy import CLOUD_WORKERS, MAX_REVIEW_FILES
from app.workers.ollama import OllamaResponseError, OllamaUnavailableError

router = APIRouter(prefix=f"{API_PREFIX}/conversations")


class ConversationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)
    ] = "New conversation"


class ConversationView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    created_at: datetime
    updated_at: datetime


class MessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)
    ]
    idempotency_key: Annotated[
        str, StringConstraints(min_length=1, max_length=128, pattern=r"\S")
    ]
    worker: ChatWorker = "auto"
    project_id: UUID | None = None
    review_files: tuple[
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)],
        ...,
    ] = Field(default=(), max_length=MAX_REVIEW_FILES)
    mode: Literal["review", "propose_edit"] = "review"
    local_only: bool = False

    @model_validator(mode="after")
    def check_review_worker(self) -> "MessageRequest":
        if (self.review_files or self.mode == "propose_edit") and self.worker not in CLOUD_WORKERS:
            raise ValueError("Review files require an explicit CLI worker.")
        if self.mode == "propose_edit" and (self.project_id is None or not self.review_files):
            raise ValueError("An edit proposal requires a project and explicit files.")
        return self


class MessageView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    role: str
    content: str
    created_at: datetime
    task_id: UUID | None = None
    route: RouteEvidence | None = None


def _message_view(row: Message) -> MessageView:
    """Expose the task a user turn queued; the stored response stays private."""
    stored = row.response_json or {}
    raw = stored.get("task_id") if row.role == "user" else None
    route = stored.get("route") if row.role == "user" else None
    return MessageView(
        id=row.id,
        role=row.role,
        content=row.content,
        created_at=row.created_at,
        task_id=UUID(raw) if isinstance(raw, str) else None,
        route=RouteEvidence.model_validate(route) if route is not None else None,
    )


def _chat(request: Request) -> ChatOrchestrator:
    return cast(ChatOrchestrator, request.app.state.chat)


@router.post("", status_code=201)
def create_conversation(
    body: ConversationRequest, request: Request, response: Response
) -> ConversationView:
    response.headers["Cache-Control"] = "no-store"
    return ConversationView.model_validate(
        _chat(request).create_conversation(body.title)
    )


@router.get("")
def list_conversations(
    request: Request,
    response: Response,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
) -> list[ConversationView]:
    response.headers["Cache-Control"] = "no-store"
    return [
        ConversationView.model_validate(row)
        for row in _chat(request).conversations(limit, offset)
    ]


@router.get("/{conversation_id}/messages")
def history(
    conversation_id: UUID,
    request: Request,
    response: Response,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
) -> list[MessageView]:
    try:
        rows = _chat(request).history(conversation_id, limit, offset)
    except ConversationNotFoundError:
        raise HTTPException(
            status_code=404, detail="The conversation does not exist."
        ) from None
    response.headers["Cache-Control"] = "no-store"
    return [_message_view(row) for row in rows]


@router.post("/{conversation_id}/messages")
async def send_message(
    conversation_id: UUID, body: MessageRequest, request: Request, response: Response
) -> TurnResult:
    try:
        result = await _chat(request).send(
            conversation_id,
            TurnRequest(
                body.message, body.idempotency_key, body.worker, body.project_id,
                body.review_files, body.mode, body.local_only,
            ),
        )
    except ConversationNotFoundError:
        raise HTTPException(
            status_code=404, detail="The conversation does not exist."
        ) from None
    except ChatProjectUnavailableError:
        raise HTTPException(
            status_code=404, detail="The selected project is unavailable."
        ) from None
    except ChatRequestConflictError:
        raise HTTPException(
            status_code=409,
            detail="That idempotency key already belongs to a different message.",
        ) from None
    except OllamaUnavailableError:
        raise HTTPException(
            status_code=503, detail="The local Ollama service is unavailable."
        ) from None
    except OllamaResponseError:
        raise HTTPException(
            status_code=502,
            detail="The local Ollama service rejected the chat request.",
        ) from None
    response.headers["Cache-Control"] = "no-store"
    if result.task_id is not None:
        response.status_code = 202
    return result
