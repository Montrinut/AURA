"""Owner-facing approval review, protected by the shared session and CSRF gate."""

from datetime import datetime
from typing import Annotated, Literal, cast
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, StringConstraints

from app.api.auth import API_PREFIX
from app.security.approvals import ApprovalService, ApprovalStatus, DecisionOutcome

router = APIRouter(prefix=f"{API_PREFIX}/approvals")


class PendingApproval(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    task_id: UUID
    scope_hash: str
    scope_json: dict[str, object]
    status: ApprovalStatus
    expires_at: datetime


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "deny"]
    scope_hash: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


def _service(request: Request) -> ApprovalService:
    return cast(ApprovalService, request.app.state.approvals)


@router.get("")
def approvals(request: Request, response: Response) -> list[PendingApproval]:
    response.headers["Cache-Control"] = "no-store"
    return [
        PendingApproval.model_validate(item)
        for item in _service(request).list_pending()
    ]


@router.post("/{approval_id}/decision")
def decide(
    approval_id: UUID, body: DecisionRequest, request: Request, response: Response
) -> dict[str, str]:
    outcome = _service(request).decide(
        approval_id, body.scope_hash, approve=body.decision == "approve"
    )
    if outcome == DecisionOutcome.NOT_FOUND:
        raise HTTPException(status_code=404, detail="The approval does not exist.")
    if outcome in {DecisionOutcome.UNAVAILABLE, DecisionOutcome.SCOPE_CHANGED}:
        raise HTTPException(
            status_code=409,
            detail="The approval is unavailable or its scope has changed.",
        )
    response.headers["Cache-Control"] = "no-store"
    return {"status": outcome.value}
