"""Replay authored model responses through the planner and conversation router."""

import json
import os
from collections import Counter
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

import pytest
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.agents.orchestrator import (
    ChatOrchestrator,
    ChatWorker,
    TurnRequest,
    TurnStatus,
)
from app.agents.planner import Planner, PlannerClient
from app.config import OllamaSettings
from app.db.engine import create_sqlite_engine
from app.db.models import Base, Project, Task, TaskStep
from app.execution.state_machine import TaskState
from app.monitoring.gpu_slot import GpuSlot
from app.schemas.plan import Plan, PlanCatalog, PlanIntent, PlanTool, WorkerHint
from app.security.approvals import ApprovalService
from app.tools.registry import ToolRegistry
from app.workers.local_tools import LOCAL_TOOL_WORKER
from app.workers.ollama import ChatMessage, OllamaClient

_DATASET = (
    Path(__file__).resolve().parents[2] / "evals" / "datasets" / "routing_basic.jsonl"
)
_PROJECT_ID = UUID("28a70f11-207c-42e2-8bec-b40a8154ca31")


class RoutingResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intent: PlanIntent | None
    steps: tuple[tuple[PlanTool, WorkerHint], ...]
    status: TurnStatus
    selected_worker: Literal["local"] | None
    queued_tools: tuple[PlanTool, ...]


class RoutingCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    language: Literal["th", "en"]
    prompt: Annotated[str, StringConstraints(min_length=1)]
    worker: ChatWorker
    project_id: UUID | None
    recordings: tuple[dict[str, object] | str, ...] = Field(min_length=1, max_length=2)
    expected: RoutingResult


_CASES = tuple(
    RoutingCase.model_validate_json(row)
    for row in _DATASET.read_text(encoding="utf-8").splitlines()
)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    project = tmp_path / "project"
    project.mkdir()
    database = create_sqlite_engine(tmp_path / "routing.db")
    Base.metadata.create_all(database)
    try:
        with Session(database) as session, session.begin():
            session.add(
                Project(
                    id=_PROJECT_ID,
                    name="Routing fixture",
                    active=True,
                    allowed_root=str(project),
                )
            )
        yield database
    finally:
        database.dispose()


class ReplayModel:
    def __init__(self, case: RoutingCase) -> None:
        self.case = case
        self.calls = 0

    async def chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        schema: Mapping[str, object] | None = None,
        think: bool | None = None,
    ) -> str:
        assert self.calls < len(self.case.recordings), (
            "Unexpected additional model request"
        )
        assert messages[-1] == {"role": "user", "content": self.case.prompt}
        assert schema is not None and set(schema["properties"]) == {"reply"}
        assert think is False
        recording = self.case.recordings[self.calls]
        self.calls += 1
        return (
            recording
            if isinstance(recording, str)
            else json.dumps(
                {"reply": recording["reply"]} if "reply" in recording else {},
                ensure_ascii=False,
            )
        )


class ObservedPlanner(Planner):
    observed: Plan | None = None

    async def plan_chat_turn(
        self,
        user_message: str,
        *,
        catalog: PlanCatalog,
        selected_project: UUID | None,
        history: Sequence[ChatMessage] = (),
        summary: str = "",
        before_model: Callable[[], Awaitable[None]] | None = None,
    ) -> Plan:
        self.observed = await super().plan_chat_turn(
            user_message,
            catalog=catalog,
            selected_project=selected_project,
            history=history,
            summary=summary,
            before_model=before_model,
        )
        return self.observed


async def evaluate_route(
    engine: Engine, case: RoutingCase, model: PlannerClient
) -> RoutingResult:
    planner = ObservedPlanner(model)
    orchestrator = ChatOrchestrator(
        engine, planner, ToolRegistry(engine, ApprovalService(engine))
    )
    conversation = orchestrator.create_conversation(case.id)
    turn = await orchestrator.send(
        conversation.id, TurnRequest(case.prompt, case.id, case.worker, case.project_id)
    )
    assert turn.requested_worker == case.worker
    observed = planner.observed
    assert (turn.task_id is not None) == (turn.status == "accepted")

    queued_tools: tuple[PlanTool, ...] = ()
    with Session(engine) as session:
        task = session.scalar(
            select(Task).where(Task.conversation_id == conversation.id)
        )
        if turn.task_id is None:
            assert task is None
        else:
            assert task is not None and task.id == turn.task_id
            assert (
                task.requested_worker == LOCAL_TOOL_WORKER
                and task.state == TaskState.READY
            )
            persisted = session.scalars(
                select(TaskStep)
                .where(TaskStep.task_id == task.id)
                .order_by(TaskStep.ordinal)
            ).all()
            assert all(step.worker == "local" for step in persisted)
            queued_tools = tuple(PlanTool(step.tool) for step in persisted)

    return RoutingResult(
        intent=observed.intent if observed else None,
        steps=tuple((step.tool, step.worker_hint) for step in observed.steps) if observed else (),
        status=turn.status,
        selected_worker=turn.selected_worker,
        queued_tools=queued_tools,
    )


def expected_route(case: RoutingCase) -> RoutingResult:
    if case.worker in {"codex", "claude"}:
        # Historical recordings stay available for baseline comparison. An
        # explicit unavailable provider now stops before local planning.
        return RoutingResult(
            intent=None, steps=(), status="worker_unavailable", selected_worker=None, queued_tools=(),
        )
    return case.expected


def test_routing_corpus_has_unique_bilingual_cases() -> None:
    languages = Counter(case.language for case in _CASES)
    assert len({case.id for case in _CASES}) == len(_CASES)
    assert languages["th"] >= 10 and languages["en"] >= 10
    for case in _CASES:
        assert case.id.startswith(f"{case.language}-")
        assert any("\u0e00" <= char <= "\u0e7f" for char in case.prompt) == (
            case.language == "th"
        )


@pytest.mark.anyio
@pytest.mark.parametrize("case", _CASES, ids=lambda case: case.id)
async def test_recorded_routing(engine: Engine, case: RoutingCase) -> None:
    model = ReplayModel(case)
    expected = expected_route(case)
    assert await evaluate_route(engine, case, model) == expected
    if expected.intent is None or expected.steps:
        assert model.calls == 0
    elif expected.status == "reply":
        assert model.calls == 1


@pytest.mark.anyio
@pytest.mark.skipif(
    os.getenv("AURA_TEST_LIVE_ROUTING") != "1",
    reason="Live Ollama evaluation is opt-in",
)
async def test_live_ollama_routing(engine: Engine) -> None:
    settings = OllamaSettings()
    model = OllamaClient(settings, GpuSlot())
    totals = Counter(case.language for case in _CASES)
    correct: Counter[str] = Counter()
    mismatches: list[str] = []
    try:
        for case in _CASES:
            actual = await evaluate_route(engine, case, model)
            if actual == expected_route(case):
                correct[case.language] += 1
            else:
                mismatches.append(case.id)
    finally:
        await model.aclose()
    count = correct.total()
    print(
        f"{settings.model} exact routing accuracy: {count}/{len(_CASES)} ({count / len(_CASES):.1%})"
    )
    for language in sorted(totals):
        print(
            f"{language}: {correct[language]}/{totals[language]} ({correct[language] / totals[language]:.1%})"
        )
    if mismatches:
        print("Mismatched cases: " + ", ".join(mismatches))
