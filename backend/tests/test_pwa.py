"""Verify the production shell routes without starting a server."""

from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.api import pwa
from app.main import create_app


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
async def test_shell_and_api_routes_remain_separate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pwa, "FRONTEND_DIST", tmp_path)
    (tmp_path / "assets").mkdir()
    (tmp_path / "icons").mkdir()
    (tmp_path / "index.html").write_text("<title>AURA</title>", encoding="utf-8")
    (tmp_path / "manifest.webmanifest").write_text('{"name":"AURA"}', encoding="utf-8")
    (tmp_path / "sw.js").write_text("// fixture", encoding="utf-8")
    (tmp_path / "assets" / "index-AbcDeFg8.js").write_text(
        "// bundle", encoding="utf-8"
    )
    (tmp_path / "assets" / "unversioned.js").write_text(
        "// private fixture", encoding="utf-8"
    )
    (tmp_path / "assets" / "anuphan-thai-400-normal-AbcDeFg8.woff2").write_bytes(
        b"synthetic font"
    )
    (tmp_path / "icons" / "aura-192.png").write_bytes(b"synthetic png")
    async with AsyncClient(
        transport=ASGITransport(app=create_app()), base_url="https://aura.test"
    ) as client:
        for path, mime in (
            ("/", "text/html"),
            ("/manifest.webmanifest", "application/manifest+json"),
            ("/sw.js", "text/javascript"),
            ("/icons/aura-192.png", "image/png"),
            ("/assets/index-AbcDeFg8.js", "text/javascript"),
            ("/assets/anuphan-thai-400-normal-AbcDeFg8.woff2", "font/woff2"),
        ):
            result = await client.get(path)
            assert result.status_code == 200
            assert result.headers["content-type"].split(";")[0] == mime
            assert result.headers["x-content-type-options"] == "nosniff"
            assert "set-cookie" not in result.headers
            assert result.headers["cache-control"] == (
                "public, max-age=31536000, immutable"
                if path.startswith("/assets/")
                else "no-cache"
            )
        assert (await client.head("/")).content == b""
        assert (await client.get("/health")).json() == {"status": "ok"}
        assert (await client.get("/api/v1/auth/session")).status_code == 401
        assert (await client.get("/api/v1/tasks/task/events")).status_code == 401
        for path in (
            "/missing",
            "/assets/unversioned.js",
            "/assets/%2e%2e%5csw.js",
            "/assets/index-Missing8.js",
            "/icons/other.png",
        ):
            assert (await client.get(path)).status_code == 404


@pytest.mark.anyio
async def test_missing_build_keeps_health_available(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pwa, "FRONTEND_DIST", tmp_path / "missing-build")
    async with AsyncClient(
        transport=ASGITransport(app=create_app()), base_url="https://aura.test"
    ) as client:
        assert (await client.get("/")).status_code == 404
        assert (await client.get("/sw.js")).status_code == 404
        assert (await client.get("/health")).status_code == 200
