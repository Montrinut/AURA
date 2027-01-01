"""Share one in-process GPU slot among local model consumers."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager


class GpuSlot:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()

    @property
    def busy(self) -> bool:
        return self._lock.locked()

    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[None]:
        async with self._lock:
            yield
