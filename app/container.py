"""Composition root: builds concrete adapters from settings (dependency injection).

This is the only module that knows which implementation backs each port. Tests,
evals, the CLI and the MCP server pass their own ``llm`` / ``data`` and get the
production wiring for everything else.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from redis.asyncio import Redis

from app.agent import ResearchAgent
from app.cache import MemoryTTLCache, RedisTTLCache, TTLCache
from app.config import Settings
from app.data import (
    CompositeMarketData,
    FixturesMarketData,
    MarketData,
    NsePublicMarketData,
    ScreenerCsvMarketData,
)
from app.jobs import (
    EventBus,
    JobQueue,
    JobService,
    JobStore,
    MemoryEventBus,
    MemoryJobQueue,
    MemoryJobStore,
    RedisEventBus,
    RedisJobQueue,
    RedisJobStore,
)
from app.llm import LLM, ClaudeLLM, DemoLLM
from app.tools import ToolRegistry


class ConfigError(ValueError):
    pass


@dataclass
class Container:
    settings: Settings
    data: MarketData
    csv: ScreenerCsvMarketData | None
    cache: TTLCache
    tools: ToolRegistry
    llm: LLM
    agent: ResearchAgent
    jobs: JobService
    queue: JobQueue
    events: EventBus
    store: JobStore
    redis: Redis | None = None
    closers: list[NsePublicMarketData] = field(default_factory=list)

    async def close(self) -> None:
        for c in self.closers:
            await c.aclose()
        if self.redis is not None:
            await self.redis.aclose()


def build_llm(settings: Settings) -> LLM:
    if settings.llm_provider == "claude":
        return ClaudeLLM(
            settings.claude_model, settings.claude_effort, settings.claude_max_tokens, settings.claude_server_fallback
        )
    return DemoLLM()


def build_data(settings: Settings) -> tuple[MarketData, ScreenerCsvMarketData | None, list[NsePublicMarketData]]:
    adapters: list[MarketData] = []
    csv: ScreenerCsvMarketData | None = None
    closers: list[NsePublicMarketData] = []
    for name in settings.source_chain():
        if name == "fixtures":
            adapters.append(FixturesMarketData())
        elif name == "csv":
            csv = ScreenerCsvMarketData.from_path(settings.csv_path) if settings.csv_path else ScreenerCsvMarketData()
            adapters.append(csv)
        elif name == "nse":
            if not settings.nse_acknowledge_terms:
                raise ConfigError(
                    "ISRA_DATA_SOURCES includes 'nse' but ISRA_NSE_ACKNOWLEDGE_TERMS is not true. Automated access "
                    "to NSE may be restricted by its terms of use; read docs/DATA_SOURCES.md first."
                )
            nse = NsePublicMarketData(
                settings.nse_base_url, settings.http_user_agent, settings.nse_min_interval_seconds,
                settings.nse_timeout_seconds,
            )
            adapters.append(nse)
            closers.append(nse)
        else:
            raise ConfigError(f"unknown data source {name!r} (expected fixtures, csv or nse)")
    data: MarketData = adapters[0] if len(adapters) == 1 else CompositeMarketData(adapters)
    return data, csv, closers


def build_container(settings: Settings, *, llm: LLM | None = None, data: MarketData | None = None) -> Container:
    needs_redis = "redis" in (
        settings.cache_backend, settings.queue_backend, settings.job_store_backend, settings.events_backend
    )
    redis = Redis.from_url(settings.redis_url) if needs_redis else None

    csv: ScreenerCsvMarketData | None = None
    closers: list[NsePublicMarketData] = []
    if data is None:
        data, csv, closers = build_data(settings)

    cache: TTLCache = RedisTTLCache(redis) if settings.cache_backend == "redis" and redis else MemoryTTLCache()
    queue: JobQueue = RedisJobQueue(redis) if settings.queue_backend == "redis" and redis else MemoryJobQueue()
    store: JobStore = RedisJobStore(redis) if settings.job_store_backend == "redis" and redis else MemoryJobStore()
    events: EventBus = RedisEventBus(redis) if settings.events_backend == "redis" and redis else MemoryEventBus()

    tools = ToolRegistry(data, cache, settings.tool_ttls())
    llm = llm or build_llm(settings)
    agent = ResearchAgent(settings, llm, tools, data)
    jobs = JobService(settings, agent, store, queue, events)
    return Container(
        settings=settings, data=data, csv=csv, cache=cache, tools=tools, llm=llm, agent=agent, jobs=jobs,
        queue=queue, events=events, store=store, redis=redis, closers=closers,
    )
