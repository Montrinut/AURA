import json
from collections.abc import Mapping, Sequence

import httpx
import pytest
from pydantic import ValidationError

from app.agents.planner import Planner
from app.config import OllamaSettings
from app.monitoring.gpu_slot import GpuSlot
from app.schemas.plan import (
    Plan,
    PlanCatalog,
    PlanIntent,
    PlanReferenceError,
    PlanTool,
    WorkerHint,
    parse_plan,
)
from app.workers.ollama import ChatMessage, OllamaClient, OllamaUnavailableError


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


CATALOG = PlanCatalog(
    tools=frozenset({PlanTool.WORKER_REVIEW, PlanTool.LIST_PROJECT_FILES}),
    workers=frozenset({WorkerHint.CLAUDE, WorkerHint.LOCAL}),
    project_ids=frozenset({"pet_transport"}),
)


def step(step_id: str = "s1", **changes: object) -> dict[str, object]:
    return {
        "id": step_id,
        "worker_hint": "claude",
        "tool": "worker.review",
        "project_id": "pet_transport",
        "instruction": "Review the selected project.",
        "depends_on": [],
        **changes,
    }


def action(*steps: dict[str, object]) -> dict[str, object]:
    return {"intent": "code_review", "requires_clarification": False, "steps": steps}


def test_plan_accepts_a_dag_with_forward_references() -> None:
    proposal = action(
        step("review", depends_on=["list"]),
        step("list", worker_hint="local", tool="list_project_files"),
    )
    plan = parse_plan(json.dumps(proposal), CATALOG)
    assert plan.intent is PlanIntent.CODE_REVIEW
    assert plan.steps[0].depends_on == ("list",)
    assert plan.steps[1].tool is PlanTool.LIST_PROJECT_FILES
    assert plan.steps[0].project_id == "pet_transport"


@pytest.mark.parametrize(
    "invalid",
    [
        {**action(step()), "intent": "anything"},
        action(step(worker_hint="unknown_worker")),
        action(step(tool="unknown_tool")),
        action(step(project_id=None)),
        action(step("s1"), step("s2"), step("s3"), step("s4")),
        action(step("s1"), step("s1")),
        action(step("s1", depends_on=["missing"])),
        action(step("s1", depends_on=["s1"])),
        action(step("s1", depends_on=["s2"]), step("s2", depends_on=["s1"])),
        action(step("s1", depends_on=["s2", "s2"]), step("s2")),
        action(step(approved=True)),
        {
            **action(step()),
            "requires_clarification": True,
            "question": "Which project?",
        },
        {**action(step()), "requires_clarification": "false"},
        {**action(step()), "intent": "chat", "reply": "Hello"},
        action(),
    ],
)
def test_invalid_plan_structure_is_rejected(invalid: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        parse_plan(json.dumps(invalid), CATALOG)


@pytest.mark.parametrize(
    ("proposal", "error"),
    [
        (step(project_id="another_project"), "unregistered project"),
        (step(worker_hint="codex"), "unavailable worker"),
        (step(tool="get_system_status", project_id=None), "unavailable tool"),
    ],
)
def test_references_must_exist_in_backend_catalog(
    proposal: dict[str, object], error: str
) -> None:
    with pytest.raises(PlanReferenceError, match=error):
        parse_plan(json.dumps(action(proposal)), CATALOG)


def test_non_action_replies_and_malformed_json() -> None:
    reply = parse_plan(
        '{"intent":"chat","reply":"Hello","requires_clarification":false}',
        PlanCatalog(),
    )
    question = parse_plan(
        '{"intent":"code_review","question":"Which project?","requires_clarification":true}',
        PlanCatalog(),
    )
    assert reply.reply == "Hello" and not reply.steps
    assert question.question == "Which project?" and not question.steps
    schema = Plan.model_json_schema()
    assert schema["properties"]["steps"]["maxItems"] == 3
    with pytest.raises(ValidationError, match="json_invalid"):
        parse_plan("{", CATALOG)


@pytest.mark.anyio
async def test_planner_repairs_once_with_schema_and_think_disabled() -> None:
    calls: list[dict[str, object]] = []
    invalid_output = "UNTRUSTED fixture text: {"

    async def fake_ollama(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        content = invalid_output if len(calls) == 1 else json.dumps(action(step()))
        return httpx.Response(200, json={"message": {"content": content}, "done": True})

    client = OllamaClient(
        OllamaSettings(think=True),
        GpuSlot(),
        transport=httpx.MockTransport(fake_ollama),
    )
    try:
        result = await Planner(client).plan("Review pet transport", catalog=CATALOG)
    finally:
        await client.aclose()

    assert result.steps[0].tool == PlanTool.WORKER_REVIEW
    assert len(calls) == 2 and all(call["think"] is False for call in calls)
    assert calls[0]["format"] == calls[1]["format"] == Plan.model_json_schema()
    sent = json.dumps(calls, ensure_ascii=False)
    assert invalid_output not in sent and "pet_transport" in sent
    assert "previous proposal" in json.dumps(calls[1]["messages"])


class StubClient:
    def __init__(self, replies: list[str | OllamaUnavailableError]) -> None:
        self.calls = 0
        self._replies = iter(replies)

    async def chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        schema: Mapping[str, object] | None = None,
        think: bool | None = None,
    ) -> str:
        self.calls += 1
        reply = next(self._replies)
        if isinstance(reply, Exception):
            raise reply
        return reply


@pytest.mark.anyio
@pytest.mark.parametrize(
    "repair", ["invalid JSON", OllamaUnavailableError("Unavailable during repair")]
)
async def test_failed_repair_returns_thai_clarification_without_steps(
    repair: str | OllamaUnavailableError,
) -> None:
    client = StubClient([json.dumps(action(step(project_id="unknown"))), repair])
    result = await Planner(client).plan("ช่วยตรวจโค้ดให้หน่อย", catalog=CATALOG)
    assert client.calls == 2
    assert result.intent is PlanIntent.CLARIFICATION and result.requires_clarification
    assert not result.steps and result.reply is None
    assert result.question and result.question.startswith("ช่วย")


@pytest.mark.anyio
async def test_valid_reply_and_first_transport_failure_do_not_trigger_repair() -> None:
    client = StubClient(
        ['{"intent":"chat","reply":"Hello","requires_clarification":false}']
    )
    assert (await Planner(client).plan("Hi", catalog=PlanCatalog())).reply == "Hello"
    assert client.calls == 1

    unavailable = StubClient([OllamaUnavailableError("Local Ollama unavailable")])
    with pytest.raises(OllamaUnavailableError, match="Local Ollama unavailable"):
        await Planner(unavailable).plan("Hi", catalog=PlanCatalog())
    assert unavailable.calls == 1
