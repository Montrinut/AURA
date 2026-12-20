import asyncio
from unittest.mock import patch

from httpx import ASGITransport, AsyncClient, Response

from app.main import app, main


def test_health_returns_only_liveness() -> None:
    async def get_health() -> Response:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.get("/health")

    response = asyncio.run(get_health())
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_server_defaults_to_loopback() -> None:
    with patch("app.main.uvicorn.run") as run:
        main()

    run.assert_called_once_with(app, host="127.0.0.1", port=8000)
