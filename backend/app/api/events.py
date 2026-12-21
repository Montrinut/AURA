"""Send durable task events over an authenticated, resumable SSE connection."""

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from sqlalchemy.exc import SQLAlchemyError

from app.api.auth import API_PREFIX
from app.db.models import TaskEvent
from app.execution.queue import TaskQueue
from app.security.auth import AuthService

router = APIRouter(prefix=f"{API_PREFIX}/tasks")

_BATCH_SIZE = 100
_POLL_INTERVAL = 0.25
_KEEPALIVE_SECONDS = 15.0
_CACHE_HEADERS = {"Cache-Control": "no-store"}


async def _stream_events(
    queue: TaskQueue,
    auth: AuthService,
    token: str,
    task_id: UUID,
    cursor: int,
    events: list[TaskEvent],
    terminal: bool,
) -> AsyncIterator[str]:
    loop = asyncio.get_running_loop()
    keepalive_at = loop.time() + _KEEPALIVE_SECONDS
    while True:
        try:
            if not await run_in_threadpool(auth.is_active, token):
                return
            for event in events:
                cursor = event.id
                data = json.dumps(event.payload_json, ensure_ascii=False)
                yield f"id: {cursor}\nevent: {event.type}\ndata: {data}\n\n"
            if terminal and len(events) < _BATCH_SIZE:
                return
            if len(events) < _BATCH_SIZE:
                if loop.time() >= keepalive_at:
                    yield ": keep-alive\n\n"
                    keepalive_at = loop.time() + _KEEPALIVE_SECONDS
                await asyncio.sleep(_POLL_INTERVAL)
            events, terminal = await run_in_threadpool(
                queue.event_batch, task_id, after_id=cursor, limit=_BATCH_SIZE
            )
        except (LookupError, SQLAlchemyError):
            # Reconnect can resume from the last event successfully delivered.
            return


@router.get("/{task_id}/events", response_class=StreamingResponse)
async def task_events(
    task_id: UUID,
    request: Request,
    last_event_id: Annotated[
        str | None, Header(max_length=19, pattern=r"^[0-9]{1,19}$")
    ] = None,
) -> Response:
    cursor = int(last_event_id) if last_event_id is not None else 0
    if cursor > 2**63 - 1:
        raise HTTPException(status_code=422, detail="Invalid Last-Event-ID.")

    queue = cast(TaskQueue, request.app.state.queue)
    try:
        events, terminal = await run_in_threadpool(
            queue.event_batch, task_id, after_id=cursor, limit=_BATCH_SIZE
        )
    except LookupError:
        raise HTTPException(
            status_code=404, detail="The task does not exist."
        ) from None
    if terminal and not events:
        return Response(status_code=204, headers=_CACHE_HEADERS)

    auth = cast(AuthService, request.app.state.auth)
    return StreamingResponse(
        _stream_events(
            queue, auth, request.state.session_token, task_id, cursor, events, terminal
        ),
        media_type="text/event-stream",
        headers={**_CACHE_HEADERS, "X-Accel-Buffering": "no"},
    )
