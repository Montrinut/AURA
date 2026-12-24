import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from http.cookies import SimpleCookie
from pathlib import Path
from unittest.mock import patch

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import select
from sqlalchemy.orm import Session
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app.api.auth import COOKIE_NAME, CSRF_HEADER
from app.config import Settings
from app.db.models import Project, SessionRecord
from app.main import create_app, main
from app.security.auth import PAIRING_SECONDS
from app.tools.system_status import BatteryStatus, SystemStatus
from app.workers.base import WorkerHealth


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def migrated_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    database_dir = tmp_path / "runtime"
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "profile"))
    monkeypatch.setenv("AURA_DATA_DIR", str(database_dir))
    monkeypatch.delenv("AURA_HOST", raising=False)
    monkeypatch.delenv("AURA_PORT", raising=False)
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(config, "head")
    return Settings(data_dir=database_dir)


@pytest.fixture
async def application(
    migrated_settings: Settings, anyio_backend: str, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[FastAPI]:
    monkeypatch.setattr(
        "app.monitoring.monitor.get_system_status",
        lambda: SystemStatus(0, 4096, 2048, None, BatteryStatus(87, True)),
    )

    async def unknown_health(_client: object) -> WorkerHealth:
        return WorkerHealth.UNKNOWN

    monkeypatch.setattr("app.workers.ollama.OllamaClient.model_health", unknown_health)
    app = create_app(migrated_settings)

    @app.api_route("/api/v1/fixture", methods=["GET", "POST"])
    async def fixture_route() -> dict[str, bool]:
        return {"ok": True}

    async with app.router.lifespan_context(app):
        yield app


@pytest.fixture
async def client(application: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(
        transport=ASGITransport(app=application), base_url="https://aura.test"
    ) as http:
        yield http


async def pair(client: AsyncClient, application: FastAPI) -> Response:
    code = application.state.auth.start_pairing()
    return await client.post("/api/v1/auth/pair", json={"code": code})


@pytest.mark.anyio
async def test_dashboard_is_authenticated_and_does_not_expose_roots(
    client: AsyncClient, application: FastAPI, tmp_path: Path
) -> None:
    paths = ("/api/v1/system/metrics", "/api/v1/settings", "/api/v1/workers")
    for path in paths:
        assert (await client.get(path)).status_code == 401
    assert (await pair(client, application)).status_code == 200
    root = str(tmp_path / "synthetic-host-path")
    with Session(application.state.engine) as session, session.begin():
        session.add_all(
            [
                Project(name="Example workspace", allowed_root=root, active=True),
                Project(name="Inactive workspace", allowed_root=root, active=False),
            ]
        )
    metrics, settings, workers = [await client.get(path) for path in paths]
    assert all(
        item.status_code == 200 and item.headers["Cache-Control"] == "no-store"
        for item in (metrics, settings, workers)
    )
    assert metrics.json() == {
        "cpu_percent": 0,
        "ram_total_bytes": 4096,
        "ram_available_bytes": 2048,
        "nvidia_gpus": None,
        "battery": {"percent": 87, "power_plugged": True},
    }
    assert root not in settings.text
    assert [item["name"] for item in settings.json()["workspaces"]] == [
        "Example workspace"
    ]
    assert settings.json()["cli_health"] == {"codex": "unknown", "claude": "unknown"}
    statuses = {worker["id"]: worker for worker in workers.json()}
    assert statuses["mock"]["mock"] is True
    assert statuses["ollama"]["availability"] == "unknown"
    assert (
        statuses["codex"]["availability"]
        == statuses["claude"]["availability"]
        == "disabled"
    )
    assert {worker["quota"] for worker in statuses.values()} == {"unknown"}


@pytest.mark.anyio
async def test_pairing_stores_only_hash_and_sets_secure_cookie(
    client: AsyncClient, application: FastAPI
) -> None:
    response = await pair(client, application)
    assert response.status_code == 200
    cookie = SimpleCookie(response.headers["Set-Cookie"])[COOKIE_NAME]
    assert cookie["httponly"] and cookie["secure"]
    assert cookie["samesite"].lower() == "strict"
    assert cookie["path"] == "/api/v1" and not cookie["domain"]
    assert response.headers["Cache-Control"] == "no-store"
    assert set(response.json()) == {"csrf_token"}
    assert cookie.value not in response.text
    assert cookie.value != response.json()["csrf_token"]

    with Session(application.state.auth.engine) as session:
        record = session.scalars(select(SessionRecord)).one()
        assert record.token_hash == sha256(cookie.value.encode("ascii")).hexdigest()
        assert record.revoked_at is None
        assert record.expires_at - record.created_at == timedelta(hours=12)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("peer", "forwarded_proto", "secure"),
    [
        ("127.0.0.1", None, False),
        ("::1", "https", True),
        ("192.0.2.10", "https", False),
    ],
)
async def test_cookie_secure_flag_uses_trusted_https_scheme(
    application: FastAPI, peer: str, forwarded_proto: str | None, secure: bool
) -> None:
    proxy = ProxyHeadersMiddleware(application, trusted_hosts="127.0.0.1,::1")
    headers = {"X-Forwarded-Proto": forwarded_proto} if forwarded_proto else {}
    async with AsyncClient(
        transport=ASGITransport(app=proxy, client=(peer, 50000)),
        base_url="http://aura.test",
        headers=headers,
    ) as http:
        response = await pair(http, application)
    assert response.status_code == 200
    cookie = SimpleCookie(response.headers["Set-Cookie"])[COOKIE_NAME]
    assert bool(cookie["secure"]) is secure


@pytest.mark.anyio
async def test_pairing_code_is_single_use_even_with_concurrent_requests(
    client: AsyncClient, application: FastAPI
) -> None:
    code = application.state.auth.start_pairing()
    first, second = await asyncio.gather(
        client.post("/api/v1/auth/pair", json={"code": code}),
        client.post("/api/v1/auth/pair", json={"code": code}),
    )
    assert sorted([first.status_code, second.status_code]) == [200, 401]
    with Session(application.state.auth.engine) as session:
        assert len(session.scalars(select(SessionRecord.id)).all()) == 1


@pytest.mark.anyio
async def test_expired_and_incorrect_pairing_codes_fail(
    client: AsyncClient, application: FastAPI
) -> None:
    with patch("app.security.auth.monotonic", return_value=100.0) as clock:
        code = application.state.auth.start_pairing()
        incorrect = "x" * 22 if code != "x" * 22 else "y" * 22
        assert (
            await client.post("/api/v1/auth/pair", json={"code": incorrect})
        ).status_code == 401
        clock.return_value = 100.0 + PAIRING_SECONDS
        assert (
            await client.post("/api/v1/auth/pair", json={"code": code})
        ).status_code == 401
    with Session(application.state.auth.engine) as session:
        assert session.scalar(select(SessionRecord.id)) is None


@pytest.mark.anyio
async def test_pairing_requires_same_origin_json_and_limits_request_body(
    client: AsyncClient, application: FastAPI
) -> None:
    code = application.state.auth.start_pairing()
    cross_origin = await client.post(
        "/api/v1/auth/pair",
        json={"code": code},
        headers={"Origin": "https://untrusted.test"},
    )
    plain_text = await client.post(
        "/api/v1/auth/pair", content="{}", headers={"Content-Type": "text/plain"}
    )
    invalid = await client.post("/api/v1/auth/pair", json={"code": ["fixture-value"]})
    oversized = await client.post("/api/v1/auth/pair", json={"code": "x" * 1024})
    assert [
        resp.status_code for resp in (cross_origin, plain_text, invalid, oversized)
    ] == [
        403,
        415,
        400,
        413,
    ]
    assert "fixture-value" not in invalid.text
    assert (
        await client.post("/api/v1/auth/pair", json={"code": code})
    ).status_code == 200


@pytest.mark.anyio
async def test_api_requires_session_and_mutations_require_csrf(
    client: AsyncClient, application: FastAPI
) -> None:
    assert (await client.get("/health")).status_code == 200
    assert (await client.get("/api/v1/fixture")).status_code == 401
    assert (await client.get("/api/v1/future")).status_code == 401
    preflight = await client.options(
        "/api/v1/fixture",
        headers={
            "Origin": "https://untrusted.test",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": CSRF_HEADER,
        },
    )
    assert preflight.status_code == 401
    assert "Access-Control-Allow-Origin" not in preflight.headers
    response = await pair(client, application)
    token = response.json()["csrf_token"]
    session = await client.get("/api/v1/auth/session")
    assert session.json() == {"csrf_token": token}
    assert session.headers["Cache-Control"] == "no-store"
    assert (await client.get("/api/v1/fixture")).status_code == 200
    assert (await client.post("/api/v1/fixture")).status_code == 403
    assert (
        await client.post("/api/v1/fixture", headers={CSRF_HEADER: "invalid"})
    ).status_code == 403
    assert (
        await client.post(
            "/api/v1/fixture",
            headers={CSRF_HEADER: token, "Origin": "https://untrusted.test"},
        )
    ).status_code == 403
    assert (
        await client.post("/api/v1/fixture", headers={CSRF_HEADER: token})
    ).status_code == 200


@pytest.mark.anyio
async def test_csrf_token_does_not_work_with_another_session(
    client: AsyncClient, application: FastAPI
) -> None:
    first = (await pair(client, application)).json()["csrf_token"]
    second = (await pair(client, application)).json()["csrf_token"]
    assert first != second
    assert (
        await client.post("/api/v1/fixture", headers={CSRF_HEADER: first})
    ).status_code == 403
    assert (
        await client.post("/api/v1/fixture", headers={CSRF_HEADER: second})
    ).status_code == 200


@pytest.mark.anyio
async def test_logout_revokes_session_and_clears_cookie(
    client: AsyncClient, application: FastAPI
) -> None:
    paired = await pair(client, application)
    old_cookie = client.cookies[COOKIE_NAME]
    assert (await client.post("/api/v1/auth/logout")).status_code == 403
    response = await client.post(
        "/api/v1/auth/logout", headers={CSRF_HEADER: paired.json()["csrf_token"]}
    )
    assert response.status_code == 204
    assert SimpleCookie(response.headers["Set-Cookie"])[COOKIE_NAME]["max-age"] == "0"
    assert (
        await client.get(
            "/api/v1/fixture", headers={"Cookie": f"{COOKIE_NAME}={old_cookie}"}
        )
    ).status_code == 401


@pytest.mark.anyio
async def test_expired_sessions_are_rejected(
    client: AsyncClient, application: FastAPI
) -> None:
    assert (await pair(client, application)).status_code == 200
    with Session(application.state.auth.engine) as db, db.begin():
        db.scalars(select(SessionRecord)).one().expires_at = datetime.now(
            UTC
        ) - timedelta(seconds=1)
    assert (await client.get("/api/v1/fixture")).status_code == 401


@pytest.mark.anyio
async def test_host_command_revokes_all_sessions_without_starting_server(
    client: AsyncClient, application: FastAPI
) -> None:
    cookies = []
    for _ in range(2):
        assert (await pair(client, application)).status_code == 200
        cookies.append(client.cookies[COOKIE_NAME])
    with patch("app.main.uvicorn.run") as run:
        main(["--revoke-sessions"])
        run.assert_not_called()

    for cookie in cookies:
        response = await client.get(
            "/api/v1/fixture", headers={"Cookie": f"{COOKIE_NAME}={cookie}"}
        )
        assert response.status_code == 401
    with Session(application.state.auth.engine) as db:
        sessions = db.scalars(select(SessionRecord)).all()
        assert len(sessions) == 2
        assert all(record.revoked_at is not None for record in sessions)


@pytest.mark.anyio
@pytest.mark.parametrize("is_console", [False, True])
async def test_pairing_code_is_announced_only_on_console(
    migrated_settings: Settings, is_console: bool
) -> None:
    app = create_app(migrated_settings, show_pairing_code=True)
    with (
        patch("app.main.sys.stdout.isatty", return_value=is_console),
        patch("app.main.print", create=True) as output,
    ):
        async with app.router.lifespan_context(app):
            assert output.call_count == int(is_console)
    if is_console:
        assert output.call_args.args[0].startswith(
            "AURA pairing code (expires in 5 minutes): "
        )
