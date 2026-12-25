"""Async chat transport for the local Ollama service."""

import asyncio
import json
from base64 import b64encode
from collections.abc import AsyncGenerator, AsyncIterator, Mapping, Sequence
from contextlib import aclosing, asynccontextmanager
from typing import Literal, TypedDict

import httpx

from app.config import OllamaSettings
from app.monitoring.gpu_slot import GpuSlot
from app.security.image_input import png_dimensions
from app.workers.base import WorkerHealth

_VISION_RESPONSE_LIMIT = 64 * 1024
_VISION_METADATA_LIMIT = 1024 * 1024
_VISION_TIMEOUT = 120


class ChatMessage(TypedDict):
    role: Literal["system", "user", "assistant"]
    content: str


class OllamaError(RuntimeError):
    """An Ollama failure with a message safe to show to the user."""


class OllamaUnavailableError(OllamaError):
    """The local service could not complete the request."""


class OllamaResponseError(OllamaError):
    """Ollama rejected the request or returned an invalid response."""


def _decode_frame(raw: str | bytes) -> tuple[str, bool]:
    try:
        frame = json.loads(raw)
    except (ValueError, RecursionError):
        raise OllamaResponseError("Ollama returned invalid JSON.") from None
    if not isinstance(frame, dict):
        raise OllamaResponseError("Ollama returned an invalid chat frame.")
    if "error" in frame:
        raise OllamaResponseError("Ollama reported an error while generating a reply.")
    done = frame.get("done")
    message = frame.get("message")
    if not isinstance(done, bool) or not isinstance(message, dict):
        raise OllamaResponseError("Ollama returned an invalid chat frame.")
    content = message.get("content", "")
    if message.get("role", "assistant") != "assistant" or not isinstance(content, str):
        raise OllamaResponseError("Ollama returned an invalid assistant message.")
    return content, done


def _check_status(response: httpx.Response) -> None:
    status = response.status_code
    if response.is_success:
        return
    if status == 404:
        raise OllamaResponseError("The configured local Ollama model is unavailable.")
    if status in {429, 502, 503, 504}:
        raise OllamaUnavailableError("The local Ollama service is busy or unavailable.")
    raise OllamaResponseError(f"Ollama rejected the chat request (HTTP {status}).")


async def _read_vision_response(response: httpx.Response, limit: int) -> bytes:
    data = bytearray()
    async for chunk in response.aiter_bytes(chunk_size=8192):
        if len(data) + len(chunk) > limit:
            raise OllamaResponseError("Ollama returned an oversized vision response.")
        data.extend(chunk)
    return bytes(data)


class OllamaClient:
    def __init__(
        self,
        settings: OllamaSettings,
        gpu_slot: GpuSlot,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._gpu_slot = gpu_slot
        self._http = httpx.AsyncClient(
            base_url="http://127.0.0.1:11434",
            transport=transport,
            timeout=httpx.Timeout(120.0, connect=3.0),
            trust_env=False,
            follow_redirects=False,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def model_health(self) -> WorkerHealth:
        """Check whether the configured model is listed without generating or loading it."""
        try:
            async with asyncio.timeout(2):
                async with self._http.stream("GET", "/api/tags") as response:
                    if response.status_code == 429:
                        return WorkerHealth.RATE_LIMITED
                    if response.status_code in {502, 503, 504}:
                        return WorkerHealth.UNAVAILABLE
                    if not response.is_success:
                        return WorkerHealth.UNKNOWN
                    data = bytearray()
                    async for chunk in response.aiter_bytes(chunk_size=8192):
                        if len(data) + len(chunk) > 256 * 1024:
                            return WorkerHealth.UNKNOWN
                        data.extend(chunk)
                payload = json.loads(data)
        except (TimeoutError, httpx.TransportError):
            return WorkerHealth.UNAVAILABLE
        except (ValueError, RecursionError, httpx.RequestError):
            return WorkerHealth.UNKNOWN
        models = payload.get("models") if isinstance(payload, dict) else None
        if not isinstance(models, list):
            return WorkerHealth.UNKNOWN
        configured = self._settings.model
        if ":" not in configured.rsplit("/", 1)[-1]:
            configured += ":latest"
        for model in models:
            if not isinstance(model, dict) or not isinstance(model.get("name"), str):
                return WorkerHealth.UNKNOWN
            if model["name"] == configured:
                return WorkerHealth.AVAILABLE
        return WorkerHealth.UNAVAILABLE

    def _payload(
        self,
        messages: Sequence[ChatMessage],
        *,
        stream: bool,
        schema: Mapping[str, object] | None,
        think: bool | None,
    ) -> dict[str, object]:
        payload: dict[str, object] = {
            "model": self._settings.model,
            "messages": list(messages),
            "options": {"num_ctx": self._settings.num_ctx},
            "keep_alive": self._settings.keep_alive,
            "think": self._settings.think if think is None else think,
            "stream": stream,
        }
        if schema is not None:
            payload["format"] = dict(schema)
        return payload

    @asynccontextmanager
    async def _response(
        self, payload: dict[str, object]
    ) -> AsyncIterator[httpx.Response]:
        async with self._gpu_slot.acquire():
            try:
                async with self._http.stream(
                    "POST", "/api/chat", json=payload
                ) as response:
                    _check_status(response)
                    yield response
            except httpx.TimeoutException:
                raise OllamaUnavailableError(
                    "The local Ollama request timed out."
                ) from None
            except httpx.RequestError:
                raise OllamaUnavailableError(
                    "Could not reach the local Ollama service."
                ) from None

    async def chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        schema: Mapping[str, object] | None = None,
        think: bool | None = None,
    ) -> str:
        """Return assistant content. Structured content still needs caller validation."""
        payload = self._payload(messages, stream=False, schema=schema, think=think)
        async with self._response(payload) as response:
            content, done = _decode_frame(await response.aread())
            if not done:
                raise OllamaResponseError("Ollama returned an incomplete chat reply.")
            return content

    async def _check_vision_model(self, model: str) -> None:
        try:
            async with self._http.stream(
                "POST", "/api/show", json={"model": model}
            ) as response:
                _check_status(response)
                metadata = json.loads(
                    await _read_vision_response(response, _VISION_METADATA_LIMIT)
                )
        except (ValueError, RecursionError):
            raise OllamaResponseError(
                "Ollama returned invalid model metadata."
            ) from None
        except httpx.RequestError:
            raise OllamaUnavailableError(
                "Could not verify the local vision model."
            ) from None

        capabilities = (
            metadata.get("capabilities") if isinstance(metadata, dict) else None
        )
        if (
            not isinstance(capabilities, list)
            or "vision" not in capabilities
            or metadata.get("remote_host")
            or metadata.get("remote_model")
        ):
            raise OllamaResponseError("An installed local vision model is required.")

    async def describe_image(self, image: bytes) -> str:
        """Describe one owner-approved image using the explicitly enabled local model."""
        model = self._settings.vision_model
        if model is None:
            raise OllamaUnavailableError("Local vision is disabled.")
        if model.lower().endswith((":cloud", "-cloud")):
            raise OllamaResponseError("An installed local vision model is required.")
        try:
            png_dimensions(image)
        except ValueError as exc:
            raise OllamaResponseError(str(exc)) from None

        model_name = model if ":" in model else f"{model}:latest"
        local_model = f"{model_name}:local"

        try:
            async with asyncio.timeout(_VISION_TIMEOUT):
                await self._check_vision_model(local_model)
                payload: dict[str, object] = {
                    "model": local_model,
                    "messages": [
                        {
                            "role": "user",
                            "content": "Briefly describe what is visible in this image.",
                            "images": [b64encode(image).decode("ascii")],
                        }
                    ],
                    "options": {"num_ctx": self._settings.num_ctx, "num_predict": 128},
                    "keep_alive": 0,
                    "think": False,
                    "stream": False,
                }
                async with self._response(payload) as response:
                    content, done = _decode_frame(
                        await _read_vision_response(response, _VISION_RESPONSE_LIMIT)
                    )
                    if not done:
                        raise OllamaResponseError(
                            "Ollama returned an incomplete vision reply."
                        )
                    return content
        except TimeoutError:
            raise OllamaUnavailableError(
                "The local vision request timed out."
            ) from None

    @asynccontextmanager
    async def stream_chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        schema: Mapping[str, object] | None = None,
    ) -> AsyncIterator[AsyncIterator[str]]:
        """Keep the connection and GPU slot through EOF, early exit, or cancellation."""
        payload = self._payload(messages, stream=True, schema=schema, think=None)
        async with self._response(payload) as response:
            async with aclosing(self._read_stream(response)) as chunks:
                yield chunks

    @staticmethod
    async def _read_stream(response: httpx.Response) -> AsyncGenerator[str, None]:
        async for line in response.aiter_lines():
            if not line.strip():
                continue
            content, done = _decode_frame(line)
            if content:
                yield content
            if done:
                return
        raise OllamaResponseError("The Ollama stream ended before its final frame.")
