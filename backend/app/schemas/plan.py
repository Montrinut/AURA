"""Validate model proposals before they can reach policy or dispatch."""

from dataclasses import dataclass
from enum import StrEnum
from graphlib import CycleError, TopologicalSorter
from typing import Annotated, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    model_validator,
)

NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class PlanIntent(StrEnum):
    CHAT = "chat"
    CLARIFICATION = "clarification"
    SYSTEM_STATUS = "system_status"
    DOWNLOADS_CONTROLS = "downloads_controls"
    LIST_PROJECT_FILES = "list_project_files"
    CODE_REVIEW = "code_review"


class WorkerHint(StrEnum):
    AUTO = "auto"
    LOCAL = "local"
    MOCK = "mock"
    CODEX = "codex"
    CLAUDE = "claude"


class PlanTool(StrEnum):
    SYSTEM_STATUS = "get_system_status"
    DOWNLOADS_CONTROLS = "read_downloads_controls"
    LIST_PROJECT_FILES = "list_project_files"
    WORKER_REVIEW = "worker.review"


class PlanStep(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    id: NonBlank
    worker_hint: WorkerHint
    tool: PlanTool
    project_id: NonBlank | None = None
    instruction: NonBlank
    depends_on: tuple[NonBlank, ...] = Field(default=(), max_length=2)

    @model_validator(mode="after")
    def check_step(self) -> Self:
        if self.tool in {PlanTool.SYSTEM_STATUS, PlanTool.DOWNLOADS_CONTROLS}:
            if self.project_id is not None:
                raise ValueError("This local read does not use a project ID.")
        elif self.project_id is None:
            raise ValueError("Project tools need a project ID.")
        if len(set(self.depends_on)) != len(self.depends_on):
            raise ValueError("Step dependencies must be unique.")
        return self


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    intent: PlanIntent
    reply: NonBlank | None = None
    requires_clarification: StrictBool
    question: NonBlank | None = None
    steps: tuple[PlanStep, ...] = Field(default=(), max_length=3)

    @model_validator(mode="after")
    def check_plan(self) -> Self:
        if self.requires_clarification:
            if self.question is None or self.steps or self.reply is not None:
                raise ValueError("A clarification must contain only a question.")
            return self
        if self.question is not None or self.intent == PlanIntent.CLARIFICATION:
            raise ValueError("A question requires clarification mode.")
        if self.intent == PlanIntent.CHAT:
            if self.reply is None or self.steps:
                raise ValueError("A chat plan must contain only a reply.")
            return self
        if not self.steps or self.reply is not None:
            raise ValueError("An action plan must contain only proposed steps.")

        graph = {step.id: step.depends_on for step in self.steps}
        if len(graph) != len(self.steps):
            raise ValueError("Plan step IDs must be unique.")
        if any(
            dependency not in graph for deps in graph.values() for dependency in deps
        ):
            raise ValueError("Step dependencies must refer to steps in the plan.")
        try:
            TopologicalSorter(graph).prepare()
        except CycleError:
            raise ValueError("Plan dependencies must be acyclic.") from None
        return self


@dataclass(frozen=True)
class PlanCatalog:
    """Names available to this request, supplied by trusted backend code."""

    tools: frozenset[PlanTool] = frozenset()
    workers: frozenset[WorkerHint] = frozenset({WorkerHint.AUTO, WorkerHint.LOCAL})
    project_ids: frozenset[str] = frozenset()


class PlanReferenceError(ValueError):
    """A known schema value was unavailable for this request."""


def parse_plan(text: str, catalog: PlanCatalog) -> Plan:
    """Validate structure and resolve all step references against the request catalog."""
    plan = Plan.model_validate_json(text)
    for step in plan.steps:
        if step.tool not in catalog.tools:
            raise PlanReferenceError("The plan references an unavailable tool.")
        if step.worker_hint not in catalog.workers:
            raise PlanReferenceError("The plan references an unavailable worker.")
        if step.project_id is not None and step.project_id not in catalog.project_ids:
            raise PlanReferenceError("The plan references an unregistered project.")
    return plan
