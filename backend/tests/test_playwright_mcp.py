from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import psutil
import pytest
from anyio import fail_after, sleep
from mcp.client import stdio

from app.db.engine import create_sqlite_engine
from app.db.models import Base
from app.execution.queue import TaskQueue, WorkerPool
from app.execution.state_machine import TransitionEvent
from app.security.approvals import ApprovalService, DecisionOutcome
from app.security.policy import BROWSER_FIXTURE_URL, BROWSER_PARTNER_URL
from app.tools.playwright_mcp import (
    _CLI,
    BrowserFixtureError,
    _call,
    _catalog_matches,
    _session,
    _verify_form,
    fixture_scope,
)
from app.tools.registry import ToolRegistry
from app.workers.workflow_browser import _installed_executable


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def browser_paths():
    node = _installed_executable("ProgramFiles", "nodejs/node.exe")
    edge_path = "Microsoft/Edge/Application/msedge.exe"
    edge = _installed_executable("ProgramFiles(x86)", edge_path) or _installed_executable(
        "ProgramFiles", edge_path
    )
    if node is None or edge is None or not _CLI.is_file():
        pytest.skip("Playwright MCP integration requires frontend npm dependencies and Edge")
    return {"node": node, "edge": edge}


@pytest.fixture
def processes(monkeypatch):
    spawned = []
    start = stdio._create_platform_compatible_process

    async def capture(*args, **kwargs):
        process = await start(*args, **kwargs)
        spawned.append(process.pid)
        return process

    monkeypatch.setattr(stdio, "_create_platform_compatible_process", capture)
    yield spawned
    assert spawned and not any(psutil.pid_exists(pid) for pid in spawned)


@pytest.mark.parametrize("url", [
    "file:///C:/fixture.html",
    "https://unapproved.aura.invalid/form",
    BROWSER_FIXTURE_URL + "?changed=1",
    BROWSER_PARTNER_URL.replace("https://", "https://other.aura.invalid@"),
])
def test_browser_scope_rejects_unapproved_url_shapes(url):
    with pytest.raises(BrowserFixtureError, match="outside"):
        fixture_scope(uuid4(), url)


@pytest.mark.anyio
async def test_mcp_redirect_and_cross_origin_requests_are_blocked(
    tmp_path: Path, browser_paths, processes
):
    with fail_after(25):
        async with _session(BROWSER_FIXTURE_URL, tmp_path, **browser_paths) as session:
            assert await _catalog_matches(session)
            assert await _verify_form(session, BROWSER_FIXTURE_URL)
            browser_processes = [
                child for child in psutil.Process(processes[-1]).children(recursive=True)
                if child.name().casefold() == "msedge.exe"
            ]
            assert browser_processes
            with pytest.raises(BrowserFixtureError):
                await _call(session, "browser_navigate", {"url": BROWSER_PARTNER_URL})
            page = BROWSER_FIXTURE_URL.replace("/form", "/redirect")
            try:
                await _call(session, "browser_navigate", {"url": page})
            except BrowserFixtureError:
                pass
            log = tmp_path / "blocked-navigation.log"
            with fail_after(5):
                while log.read_text(encoding="utf-8").splitlines() != ["blocked", "blocked"]:
                    await sleep(0.05)
            await _call(session, "browser_close")
        with fail_after(5):
            while any(child.is_running() for child in browser_processes):
                await sleep(0.05)


@pytest.mark.anyio
async def test_partner_fixture_requires_a_separate_exact_approval(
    tmp_path: Path, browser_paths, processes
):
    engine = create_sqlite_engine(tmp_path / "browser.db")
    Base.metadata.create_all(engine)
    try:
        queue = TaskQueue(engine, lease_duration=timedelta(minutes=2))
        service = ApprovalService(engine)
        registry = ToolRegistry(engine, service)
        task = queue.enqueue(goal="Verify disposable browser fixture", idempotency_key=str(uuid4()))
        queue.advance(task.id, TransitionEvent.START_PLANNING)
        queue.advance(task.id, TransitionEvent.PLAN_READY)
        running = queue.claim(task.id, WorkerPool.LOCAL)
        assert running is not None and running.lease_id is not None

        def approve(url):
            scope = registry.browser_fixture_scope(task.id, url)
            assert scope.payload()["browser_fixture"] == {"url": url}
            approval = service.request(scope)
            assert approval is not None
            assert service.decide(approval.id, approval.scope_hash, approve=True) == DecisionOutcome.APPROVED
            return approval.id

        call = {"task_id": task.id, "lease_id": running.lease_id}
        local_approval = approve(BROWSER_FIXTURE_URL)
        assert not await registry.run_browser_fixture(
            BROWSER_PARTNER_URL, approval_id=local_approval, **call
        )
        assert await registry.run_browser_fixture(
            BROWSER_PARTNER_URL, approval_id=approve(BROWSER_PARTNER_URL), **call
        )
        assert await registry.run_browser_fixture(
            BROWSER_FIXTURE_URL, approval_id=local_approval, **call
        )
        assert not await registry.run_browser_fixture(
            BROWSER_FIXTURE_URL, approval_id=local_approval, **call
        )
    finally:
        engine.dispose()
