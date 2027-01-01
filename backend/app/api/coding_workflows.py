"""Paired submission and status for the scoped coding workflow."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.api.auth import API_PREFIX
from app.api.tasks import _TaskCreationRoute
from app.execution.coding_workflow import (
    CodingWorkflowError,
    CodingWorkflows,
    Provider,
    ProviderInput,
)
from app.execution.workspace import WorkspaceExportError
from app.projects import ProjectUnavailableError
from app.security.paths import UnsafePathError
from app.security.policy import MAX_REVIEW_FILES

router = APIRouter(
    prefix=f"{API_PREFIX}/coding-workflows", route_class=_TaskCreationRoute
)


class RoleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: Provider
    instruction: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)
    ]
    files: tuple[
        Annotated[
            str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)
        ],
        ...,
    ] = Field(
        min_length=1,
        max_length=MAX_REVIEW_FILES,
    )

    def role_input(self) -> ProviderInput:
        return ProviderInput(self.provider, self.instruction, self.files)


class CodingWorkflowRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: Annotated[
        str, StringConstraints(min_length=1, max_length=128, pattern=r"\S")
    ]
    project_id: UUID
    reviewer: RoleRequest
    implementer: RoleRequest


def _service(request: Request, response: Response) -> CodingWorkflows:
    response.headers["Cache-Control"] = "no-store"
    service = getattr(request.app.state, "coding_workflows", None)
    if not isinstance(service, CodingWorkflows):
        raise HTTPException(503, "Coding workflows are unavailable.")
    return service


@router.post("", status_code=202)
def create(
    body: CodingWorkflowRequest, request: Request, response: Response
) -> dict[str, object]:
    service = _service(request, response)
    try:
        workflow_id = service.create(
            body.idempotency_key,
            body.project_id,
            body.reviewer.role_input(),
            body.implementer.role_input(),
        )
    except (
        CodingWorkflowError,
        WorkspaceExportError,
        UnsafePathError,
        UnicodeError,
        OSError,
    ):
        raise HTTPException(
            409, "The coding workflow scope is unavailable or has changed."
        ) from None
    except ProjectUnavailableError:
        raise HTTPException(404, "The registered project is unavailable.") from None
    response.headers["Location"] = f"{API_PREFIX}/coding-workflows/{workflow_id}"
    return service.view(workflow_id)


@router.get("/{workflow_id}")
def read(workflow_id: UUID, request: Request, response: Response) -> dict[str, object]:
    try:
        return _service(request, response).view(workflow_id)
    except LookupError:
        raise HTTPException(404, "The coding workflow is unavailable.") from None
