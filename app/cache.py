"""TTL cache port for tool results: in-memory (default) and Redis.

Tool results are cached by ``(tool, canonical JSON args)`` with a per-tool TTL
(quotes: a minute; statements and shareholding: a day). This is what makes
"research these 10 tickers" cheap when tickers repeat across jobs, and what keeps
an opt-in public-endpoint adapter polite: a repeated question never re-fetches.
"""

from __future__ import annotations

import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Protocol

from redis.asyncio import Redis


class TTLCache(Protocol):
    async def get(self, key: str) -> str | None: ...
    async def set(self, key: str, value: str, ttl_seconds: int) -> None: ...
    async def clear(self) -> None: ...


class MemoryTTLCache:
    def __init__(self, max_entries: int = 5_000, clock: Callable[[], float] = time.monotonic) -> None:
        self._data: OrderedDict[str, tuple[float, str]] = OrderedDict()
        self._max = max_entries
        self._clock = clock
        self.hits = 0
        self.misses = 0

    async def get(self, key: str) -> str | None:
        item = self._data.get(key)
        if item is None or item[0] <= self._clock():
            if item is not None:
                del self._data[key]
            self.misses += 1
            return None
        self._data.move_to_end(key)
        self.hits += 1
        return item[1]

    async def set(self, key: str, value: str, ttl_seconds: int) -> None:
        if ttl_seconds <= 0:
            return
        self._data[key] = (self._clock() + ttl_seconds, value)
        self._data.move_to_end(key)
        while len(self._data) > self._max:
            self._data.popitem(last=False)

    async def clear(self) -> None:
        self._data.clear()


class RedisTTLCache:
    PREFIX = "isra:cache:"

    def __init__(self, redis: Redis) -> None:
        self._r = redis

    async def get(self, key: str) -> str | None:
        raw = await self._r.get(self.PREFIX + key)
        if raw is None:
            return None
        return raw.decode() if isinstance(raw, bytes) else str(raw)

    async def set(self, key: str, value: str, ttl_seconds: int) -> None:
        if ttl_seconds > 0:
            await self._r.set(self.PREFIX + key, value, ex=ttl_seconds)

    async def clear(self) -> None:
        async for k in self._r.scan_iter(match=self.PREFIX + "*"):
            await self._r.delete(k)
