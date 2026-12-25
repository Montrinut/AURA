import json
import subprocess
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api import desktop
from app.api.auth import CSRF_HEADER
from app.config import Settings
from app.main import create_app

STOP = "/api/v1/desktop/stop"
STOPPED = {
    "version": 1,
    "enabled": True,
    "owner": "HUMAN",
    "stopped": True,
    "accepted": True,
    "action_unconfirmed": False,
}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def application(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[FastAPI]:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("AURA_DATA_DIR", str(data_dir))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "profile"))
    command.upgrade(
        Config(str(Path(__file__).resolve().parents[1] / "alembic.ini")), "head"
    )
    app = create_app(Settings(data_dir=data_dir))
    async with app.router.lifespan_context(app):
        yield app


@pytest.fixture
async def client(application: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(
        transport=ASGITransport(app=application), base_url="https://aura.test"
    ) as http:
        yield http


async def pair(client: AsyncClient, application: FastAPI) -> dict[str, str]:
    code = application.state.auth.start_pairing()
    response = await client.post("/api/v1/auth/pair", json={"code": code})
    assert response.status_code == 200
    return {CSRF_HEADER: response.json()["csrf_token"]}


def fake_run(
    monkeypatch: pytest.MonkeyPatch, stdout: bytes | Exception
) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        calls.append({"argv": argv, **kwargs})
        if isinstance(stdout, Exception):
            raise stdout
        return subprocess.CompletedProcess(argv, 0, stdout)

    # Replace only this module's reference so background samplers keep the real subprocess.
    monkeypatch.setattr(
        desktop, "subprocess", SimpleNamespace(**{**vars(subprocess), "run": run})
    )
    return calls


@pytest.mark.anyio
async def test_stop_requires_a_paired_session_and_csrf(
    client: AsyncClient, application: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = fake_run(monkeypatch, json.dumps(STOPPED).encode())
    assert (await client.post(STOP)).status_code == 401
    csrf = await pair(client, application)
    assert (await client.post(STOP)).status_code in (401, 403)
    assert calls == []
    response = await client.post(STOP, headers=csrf)
    assert response.status_code == 200
    assert response.json() == {"status": "stopped"}
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.anyio
async def test_stop_runs_only_the_fixed_argument_list(
    client: AsyncClient, application: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = fake_run(monkeypatch, json.dumps(STOPPED).encode())
    csrf = await pair(client, application)
    await client.post(STOP, headers=csrf, json={"command": "toggle"})
    assert len(calls) == 1
    assert calls[0]["argv"][-3:] == ["desktop_helper", "--control", "stop"]
    assert calls[0]["shell"] is False


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("stdout", "status", "expected"),
    [
        (b"null", 200, "inactive"),
        (json.dumps({**STOPPED, "enabled": False}).encode(), 200, "inactive"),
        (json.dumps({**STOPPED, "accepted": False}).encode(), 503, None),
        (json.dumps({**STOPPED, "owner": "AI"}).encode(), 503, None),
        (json.dumps({**STOPPED, "stopped": False}).encode(), 503, None),
        (
            json.dumps({**STOPPED, "action_unconfirmed": True}).encode(),
            200,
            "stopped_unconfirmed",
        ),
        (json.dumps({**STOPPED, "action_unconfirmed": "yes"}).encode(), 503, None),
        (
            json.dumps(
                {
                    key: value
                    for key, value in STOPPED.items()
                    if key != "action_unconfirmed"
                }
            ).encode(),
            200,
            "stopped_unconfirmed",
        ),
        (b"not json", 503, None),
        (b"[]", 503, None),
        (subprocess.TimeoutExpired("x", 4), 503, None),
        (subprocess.CalledProcessError(1, "x"), 503, None),
        (OSError("missing"), 503, None),
    ],
)
async def test_stop_result_mapping_never_reports_unconfirmed_stop(
    client: AsyncClient,
    application: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
    stdout: bytes | Exception,
    status: int,
    expected: str | None,
) -> None:
    fake_run(monkeypatch, stdout)
    csrf = await pair(client, application)
    response = await client.post(STOP, headers=csrf)
    assert response.status_code == status
    if expected:
        assert response.json() == {"status": expected}
