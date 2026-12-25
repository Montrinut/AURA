import asyncio
import json
import struct
from base64 import b64decode
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

from app.config import ConfigurationError, OllamaSettings, load_settings
from app.monitoring.gpu_slot import GpuSlot
from app.workers.base import WorkerHealth
from app.workers.ollama import (
    ChatMessage,
    OllamaClient,
    OllamaResponseError,
    OllamaUnavailableError,
)

MESSAGES: list[ChatMessage] = [{"role": "user", "content": "สวัสดี"}]
VISION_IMAGE = (
    Path(__file__).parents[2] / "desktop_helper/tests/fixtures/ocr-en.png"
).read_bytes()


@pytest.mark.anyio
@pytest.mark.parametrize("model", [None, "fixture:cloud", "fixture-cloud"])
async def test_vision_disabled_or_cloud_name_sends_nothing(model: str | None) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        pytest.fail(f"Unexpected request to {request.url.path}")

    client = OllamaClient(
        OllamaSettings(vision_model=model),
        GpuSlot(),
        transport=httpx.MockTransport(respond),
    )
    try:
        with pytest.raises((OllamaUnavailableError, OllamaResponseError)):
            await client.describe_image(b"fixture")
    finally:
        await client.aclose()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "metadata",
    [
        {"capabilities": ["completion"]},
        {"capabilities": ["vision"], "remote_host": "https://example.invalid"},
        {"capabilities": ["vision"], "remote_model": "other"},
    ],
)
async def test_vision_rejects_model_before_sending_image(
    metadata: dict[str, object],
) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/show"
        assert json.loads(request.content) == {"model": "fixture:latest:local"}
        return httpx.Response(200, json=metadata)

    client = OllamaClient(
        OllamaSettings(vision_model="fixture"),
        GpuSlot(),
        transport=httpx.MockTransport(respond),
    )
    try:
        with pytest.raises(OllamaResponseError, match="installed local vision model"):
            await client.describe_image(VISION_IMAGE)
    finally:
        await client.aclose()


@pytest.mark.anyio
@pytest.mark.parametrize("oversized", [False, True])
async def test_enabled_vision_waits_for_shared_slot_and_bounds_replies(
    oversized: bool,
) -> None:
    slot = GpuSlot()
    checked_model = asyncio.Event()
    sent_image = asyncio.Event()

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "127.0.0.1"
        if request.url.path == "/api/show":
            checked_model.set()
            return httpx.Response(200, json={"capabilities": ["vision"]})
        assert request.url.path == "/api/chat"
        payload = json.loads(request.content)
        assert payload["model"] == "fixture:latest:local"
        assert b64decode(payload["messages"][0]["images"][0]) == VISION_IMAGE
        assert payload["keep_alive"] == 0 and payload["options"]["num_predict"] == 128
        sent_image.set()
        if oversized:
            return httpx.Response(200, content=b"x" * (64 * 1024 + 1))
        return httpx.Response(
            200, json={"done": True, "message": {"content": "AURA 123"}}
        )

    client = OllamaClient(
        OllamaSettings(vision_model="fixture"),
        slot,
        transport=httpx.MockTransport(respond),
    )
    try:
        with pytest.raises(OllamaResponseError, match="4 MiB"):
            await client.describe_image(b"x" * (4 * 1024 * 1024 + 1))
        huge = VISION_IMAGE[:16] + struct.pack(">II", 4096, 4096) + VISION_IMAGE[24:]
        with pytest.raises(OllamaResponseError, match="dimensions"):
            await client.describe_image(huge)
        assert not checked_model.is_set()
        async with slot.acquire():
            task = asyncio.create_task(client.describe_image(VISION_IMAGE))
            await asyncio.wait_for(checked_model.wait(), timeout=1)
            assert not sent_image.is_set()
        if oversized:
            with pytest.raises(OllamaResponseError, match="oversized"):
                await asyncio.wait_for(task, timeout=1)
        else:
            assert await asyncio.wait_for(task, timeout=1) == "AURA 123"
        assert sent_image.is_set()
    finally:
        await client.aclose()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("status", "payload", "expected"),
    [
        (200, {"models": [{"name": "fixture:latest"}]}, WorkerHealth.AVAILABLE),
        (200, {"models": [{"name": "other:latest"}]}, WorkerHealth.UNAVAILABLE),
        (200, {"models": [{"invalid": True}]}, WorkerHealth.UNKNOWN),
        (429, {}, WorkerHealth.RATE_LIMITED),
        (503, {}, WorkerHealth.UNAVAILABLE),
    ],
)
async def test_model_health_reads_only_local_model_list(status, payload, expected):
    def respond(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert str(request.url) == "http://127.0.0.1:11434/api/tags"
        assert not request.content
        return httpx.Response(status, json=payload)

    client = OllamaClient(
        OllamaSettings(model="fixture"),
        GpuSlot(),
        transport=httpx.MockTransport(respond),
    )
    try:
        assert await client.model_health() == expected
    finally:
        await client.aclose()


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def fake_ollama() -> tuple[FastAPI, list[dict[str, object]]]:
    server = FastAPI()
    requests: list[dict[str, object]] = []

    @server.post("/api/chat")
    async def chat(request: Request):
        body = await request.json()
        requests.append(body)
        if not body["stream"]:
            return {
                "message": {"role": "assistant", "content": '{"reply":"สวัสดี"}'},
                "done": True,
            }

        async def frames() -> AsyncIterator[bytes]:
            yield b'{"message":{"thinking":"private","content":""},"done":false}\n'
            content = '{"message":{"content":"สวัสดี"},"done":false}\n'.encode()
            yield content[:25]
            yield content[25:]
            yield b'\n{"message":{"content":"!"},"done":true}\n'

        return StreamingResponse(frames(), media_type="application/x-ndjson")

    return server, requests


@pytest.mark.anyio
async def test_chat_uses_toml_config_and_json_schema(
    fake_ollama: tuple[FastAPI, list[dict[str, object]]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    config_dir = tmp_path / "AURA"
    config_dir.mkdir()
    config_file = config_dir / "config.toml"
    config_file.write_text(
        '[ollama]\nmodel = "qwen3:4b"\nnum_ctx = 4096\nkeep_alive = 0\nthink = true\n',
        encoding="utf-8",
    )
    settings = load_settings().ollama
    schema = {"type": "object", "properties": {"reply": {"type": "string"}}}
    server, requests = fake_ollama
    client = OllamaClient(
        settings, GpuSlot(), transport=httpx.ASGITransport(app=server)
    )
    try:
        reply = await client.chat(MESSAGES, schema=schema)
    finally:
        await client.aclose()

    assert json.loads(reply) == {"reply": "สวัสดี"}
    assert requests == [
        {
            "model": "qwen3:4b",
            "messages": MESSAGES,
            "options": {"num_ctx": 4096},
            "keep_alive": 0,
            "think": True,
            "stream": False,
            "format": schema,
        }
    ]
    config_file.write_text("[ollama]\nnum_ctx = 0\n", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="Invalid AURA settings"):
        load_settings()


@pytest.mark.anyio
async def test_stream_yields_only_content_and_accepts_a_final_content_frame(
    fake_ollama: tuple[FastAPI, list[dict[str, object]]],
) -> None:
    server, requests = fake_ollama
    client = OllamaClient(
        OllamaSettings(), GpuSlot(), transport=httpx.ASGITransport(app=server)
    )
    try:
        async with client.stream_chat(MESSAGES) as stream:
            assert [chunk async for chunk in stream] == ["สวัสดี", "!"]
    finally:
        await client.aclose()
    assert requests == [
        {
            "model": "qwen3:1.7b",
            "messages": MESSAGES,
            "options": {"num_ctx": 2048},
            "keep_alive": "5m",
            "think": False,
            "stream": True,
        }
    ]


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["cancel", "early_exit"])
async def test_gpu_slot_stays_held_until_stream_closes(mode: str) -> None:
    slot = GpuSlot()
    first_chunk = asyncio.Event()
    finish_first = asyncio.Event()
    first_closed = asyncio.Event()
    second_started = asyncio.Event()

    class OpenStream(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield b'{"message":{"content":"first"},"done":false}\n'
            await asyncio.Future()

        async def aclose(self) -> None:
            first_closed.set()

    async def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body["stream"]:
            return httpx.Response(200, stream=OpenStream())
        assert first_closed.is_set()
        second_started.set()
        return httpx.Response(
            200, json={"message": {"content": "second"}, "done": True}
        )

    first = OllamaClient(OllamaSettings(), slot, transport=httpx.MockTransport(respond))
    second = OllamaClient(
        OllamaSettings(model="qwen3:4b"), slot, transport=httpx.MockTransport(respond)
    )

    async def stream_once() -> None:
        async with first.stream_chat(MESSAGES) as chunks:
            assert await anext(chunks) == "first"
            first_chunk.set()
            if mode == "cancel":
                await anext(chunks)
            else:
                await finish_first.wait()

    async def chat_next() -> str:
        return await second.chat(MESSAGES)

    running = asyncio.create_task(stream_once())
    waiting: asyncio.Task[str] | None = None
    try:
        await asyncio.wait_for(first_chunk.wait(), 2)
        waiting = asyncio.create_task(chat_next())
        await asyncio.sleep(0)
        assert not second_started.is_set() and not first_closed.is_set()
        if mode == "cancel":
            running.cancel()
            with pytest.raises(asyncio.CancelledError):
                await running
        else:
            finish_first.set()
            await asyncio.wait_for(running, 2)
        assert await asyncio.wait_for(waiting, 2) == "second"
    finally:
        tasks = [running] if waiting is None else [running, waiting]
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await first.aclose()
        await second.aclose()


@pytest.mark.anyio
@pytest.mark.parametrize("failure", [httpx.ConnectError, httpx.ReadTimeout])
@pytest.mark.parametrize("streamed", [False, True])
async def test_ollama_unavailable_fails_once_and_releases_slot(
    failure: type[httpx.RequestError], streamed: bool
) -> None:
    calls = 0

    async def unavailable(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.url.host == "127.0.0.1"
        raise failure("fixture detail", request=request)

    slot = GpuSlot()
    client = OllamaClient(
        OllamaSettings(), slot, transport=httpx.MockTransport(unavailable)
    )
    try:
        message = "timed out" if failure is httpx.ReadTimeout else "Could not reach"
        with pytest.raises(OllamaUnavailableError, match=message):
            if streamed:
                async with client.stream_chat(MESSAGES):
                    pytest.fail("Unavailable transport unexpectedly returned a stream")
            else:
                await client.chat(MESSAGES)
        assert calls == 1
        async with asyncio.timeout(1), slot.acquire():
            pass
    finally:
        await client.aclose()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("status", "body", "error", "message"),
    [
        (
            404,
            b'{"error":"internal details"}',
            OllamaResponseError,
            "model is unavailable",
        ),
        (
            503,
            b'{"error":"internal details"}',
            OllamaUnavailableError,
            "busy or unavailable",
        ),
        (200, b"not JSON", OllamaResponseError, "invalid JSON"),
        (
            200,
            b'{"message":{"content":"partial"},"done":false}',
            OllamaResponseError,
            "incomplete",
        ),
    ],
)
async def test_ollama_rejects_unsuccessful_or_invalid_replies(
    status: int, body: bytes, error: type[Exception], message: str
) -> None:
    transport = httpx.MockTransport(
        lambda request: httpx.Response(status, content=body)
    )
    client = OllamaClient(OllamaSettings(), GpuSlot(), transport=transport)
    try:
        with pytest.raises(error, match=message) as failure:
            await client.chat(MESSAGES)
        assert "internal details" not in str(failure.value)
    finally:
        await client.aclose()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("trailer", "message"),
    [
        (b'{"error":"private"}\n', "reported an error"),
        (b"", "ended before its final frame"),
    ],
)
async def test_truncated_and_failed_streams_are_not_reported_as_success(
    trailer: bytes, message: str
) -> None:
    partial = b'{"message":{"content":"partial"},"done":false}\n'
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, content=partial + trailer)
    )
    client = OllamaClient(OllamaSettings(), GpuSlot(), transport=transport)
    try:
        with pytest.raises(OllamaResponseError, match=message):
            async with client.stream_chat(MESSAGES) as stream:
                assert await anext(stream) == "partial"
                await anext(stream)
    finally:
        await client.aclose()
