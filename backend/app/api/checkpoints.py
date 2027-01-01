"""Paired review and approval requests for retained CLI proposals."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, StringConstraints

from app.api.auth import API_PREFIX
from app.execution.checkpoints import ChangeAction, CheckpointError, CheckpointService
from app.projects import ProjectUnavailableError
from app.security.paths import UnsafePathError

router = APIRouter(prefix=f"{API_PREFIX}/tasks")


class OperationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["verify_diff", "apply_diff", "rollback_diff"]
    diff_sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


def _service(request: Request, response: Response) -> CheckpointService:
    response.headers["Cache-Control"] = "no-store"
    service = getattr(request.app.state, "checkpoints", None)
    if not isinstance(service, CheckpointService):
        raise HTTPException(404, "Checkpoint reviews are unavailable.")
    return service


@router.get("/{task_id}/checkpoint")
def review(task_id: UUID, request: Request, response: Response) -> dict[str, object]:
    try:
        return _service(request, response).review_cli_proposal(task_id)
    except LookupError:
        raise HTTPException(404, "The edit checkpoint is unavailable.") from None


@router.post("/{task_id}/checkpoint", status_code=202)
def request_operation(
    task_id: UUID, body: OperationRequest, request: Request, response: Response,
) -> dict[str, UUID]:
    try:
        operation = _service(request, response).request_operation(
            task_id, ChangeAction(body.action), body.diff_sha256,
        )
    except LookupError:
        raise HTTPException(404, "The edit checkpoint is unavailable.") from None
    except (CheckpointError, ProjectUnavailableError, UnsafePathError):
        raise HTTPException(409, "The reviewed checkpoint cannot perform this operation.") from None
    return {"task_id": operation}
