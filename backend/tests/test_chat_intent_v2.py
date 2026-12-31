import asyncio
import json
import os
from pathlib import Path
from statistics import median
from time import perf_counter
from uuid import UUID

import httpx
import pytest
from pydantic import BaseModel

from app.agents.planner import Planner
from app.config import OllamaSettings
from app.monitoring.gpu_slot import GpuSlot
from app.schemas.plan import Plan, PlanCatalog, PlanIntent, PlanTool
from app.tools.system_status import get_system_status
from app.workers.explorer import explorer_request
from app.workers.ollama import ChatMessage, OllamaClient, OllamaError

PROJECT = UUID("28a70f11-207c-42e2-8bec-b40a8154ca31")
CATALOG = PlanCatalog(
    tools=frozenset({
        PlanTool.SYSTEM_STATUS, PlanTool.LIST_PROJECT_FILES, PlanTool.DOWNLOADS_CONTROLS,
    }),
    project_ids=frozenset({str(PROJECT)}),
)
INTENTS = {
    PlanTool.SYSTEM_STATUS: PlanIntent.SYSTEM_STATUS,
    PlanTool.LIST_PROJECT_FILES: PlanIntent.LIST_PROJECT_FILES,
    PlanTool.DOWNLOADS_CONTROLS: PlanIntent.DOWNLOADS_CONTROLS,
}
DATA = Path(__file__).resolve().parents[2] / "evals" / "datasets" / "chat_intent_v2.jsonl"


class Case(BaseModel):
    id: str
    prompt: str
    expected: str
    project: bool = False
    previous: str | None = None


CASES = tuple(Case.model_validate_json(row) for row in DATA.read_text(encoding="utf-8").splitlines())


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def response_for(tool: PlanTool) -> str:
    step = {
        "id": "read", "tool": tool, "worker_hint": "local",
        "instruction": "Read the requested information.",
    }
    if tool == PlanTool.LIST_PROJECT_FILES:
        step["project_id"] = str(PROJECT)
    return json.dumps({"intent": INTENTS[tool], "requires_clarification": False, "steps": [step]})


class Replay:
    def __init__(self, replies: tuple[str, ...]) -> None:
        self.replies = iter(replies)
        self.schemas: list[set[str]] = []
        self.messages: list[list[ChatMessage]] = []

    async def chat(self, messages, *, schema=None, think=None):
        assert think is False and schema is not None
        self.schemas.append(set(schema["properties"]))
        self.messages.append(list(messages))
        return next(self.replies)


async def plan_case(planner: Planner, case: Case) -> Plan:
    history: list[ChatMessage] = []
    if case.previous:
        history.extend((
            {"role": "user", "content": case.previous},
            {"role": "assistant", "content": "Synthetic prior reply."},
        ))
    return await planner.plan_chat_turn(
        case.prompt, catalog=CATALOG, selected_project=PROJECT if case.project else None,
        history=history, summary="Synthetic previous conversation summary.",
    )


def outcome(plan: Plan) -> str:
    assert len(plan.steps) <= 1
    return plan.steps[0].tool.value if plan.steps else plan.intent.value


@pytest.mark.anyio
@pytest.mark.parametrize("case", CASES, ids=lambda case: case.id)
async def test_bilingual_chat_intent(case: Case) -> None:
    assert explorer_request(case.prompt) is None
    action = case.expected in CATALOG.tools
    replies = (response_for(PlanTool(case.expected)),) if action else ('{"reply":"Synthetic reply."}',)
    model = Replay(replies)
    plan = await plan_case(Planner(model), case)
    assert outcome(plan) == case.expected
    if action:
        if case.id in {"en-files", "th-files"}:
            assert not model.schemas
        else:
            assert len(model.schemas) == 1 and "intent" in model.schemas[0]
            assert len(model.messages[0]) == 2
        assert plan.steps[0].project_id == (str(PROJECT) if case.project else None)
    elif case.expected == "chat":
        assert model.schemas == [{"reply"}]
    else:
        assert not model.schemas


@pytest.mark.anyio
@pytest.mark.parametrize("bad", [
    "not JSON",
    response_for(PlanTool.LIST_PROJECT_FILES),
    response_for(PlanTool.SYSTEM_STATUS).replace('"local"', '"claude"'),
    response_for(PlanTool.SYSTEM_STATUS).replace('"system_status"', '"code_review"'),
])
async def test_scoped_model_cannot_escape_or_retry_more_than_once(bad: str) -> None:
    case = CASES[0]
    model = Replay((bad, bad))
    plan = await plan_case(Planner(model), case)
    assert outcome(plan) == "clarification" and len(model.schemas) == 2


@pytest.mark.anyio
async def test_scoped_model_can_recover_from_invalid_json() -> None:
    model = Replay(("not JSON", response_for(PlanTool.SYSTEM_STATUS)))
    assert outcome(await plan_case(Planner(model), CASES[0])) == "get_system_status"
    assert len(model.schemas) == 2


@pytest.mark.anyio
async def test_scoped_file_proposal_cannot_replace_the_host_project() -> None:
    correct = response_for(PlanTool.LIST_PROJECT_FILES)
    model = Replay((correct.replace(str(PROJECT), str(UUID(int=1))), correct))
    case = Case(id="en-scoped-files", prompt="Could I see the project files?",
                expected=PlanTool.LIST_PROJECT_FILES, project=True)
    plan = await plan_case(Planner(model), case)
    assert outcome(plan) == case.expected
    assert plan.steps[0].project_id == str(PROJECT)
    assert len(model.schemas) == 2


@pytest.mark.anyio
@pytest.mark.skipif(os.getenv("AURA_TEST_LIVE_INTENT") != "1", reason="Live Ollama evaluation is opt-in")
@pytest.mark.parametrize("tag", ["qwen3:1.7b", "qwen3:4b"])
async def test_live_bilingual_intent(tag: str) -> None:
    model = OllamaClient(OllamaSettings(model=tag, keep_alive="15s"), GpuSlot())
    planner = Planner(model)
    measurements, latencies, mismatches = [], [], []
    proposed = correctly_proposed = unexpected = errors = 0

    async def sample() -> None:
        while True:
            measurements.append(await asyncio.to_thread(get_system_status))
            await asyncio.sleep(0.3)

    sampling = asyncio.create_task(sample())
    try:
        for case in CASES:
            start = perf_counter()
            try:
                actual = outcome(await plan_case(planner, case))
            except OllamaError:
                actual = "unavailable"
                errors += 1
            latencies.append((perf_counter() - start) * 1000)
            proposed += actual in CATALOG.tools
            correctly_proposed += actual in CATALOG.tools and case.expected == actual
            unexpected += actual in CATALOG.tools and case.expected not in CATALOG.tools
            if actual != case.expected:
                mismatches.append((case.id, actual))
    finally:
        sampling.cancel()
        await asyncio.gather(sampling, return_exceptions=True)
        await model.aclose()
        async with httpx.AsyncClient(trust_env=False, timeout=10) as local:
            response = await local.post(
                "http://127.0.0.1:11434/api/generate", json={"model": tag, "keep_alive": 0}
            )
            response.raise_for_status()
    positives = sum(case.expected in CATALOG.tools for case in CASES)
    ram = [(sample.ram_total_bytes - sample.ram_available_bytes) / 2**20 for sample in measurements]
    vram = [
        gpu.memory_used_mib for sample in measurements for gpu in sample.nvidia_gpus or ()
        if gpu.memory_used_mib is not None
    ]
    print(
        f"{tag}: {len(CASES) - len(mismatches)}/{len(CASES)} exact; "
        f"precision {correctly_proposed}/{proposed}; recall {correctly_proposed}/{positives}; "
        f"unexpected plans {unexpected}; transport errors {errors}; "
        f"p50 {median(latencies):.0f} ms; max {max(latencies):.0f} ms; "
        f"peak sampled host RAM MiB {max(ram, default=None)}; "
        f"peak sampled GPU MiB {max(vram, default=None)}; samples {len(measurements)}; "
        f"differences {mismatches}"
    )
    assert errors == 0 and unexpected == 0
