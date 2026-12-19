"""Background research jobs: "research these 10 tickers".

* ``JobQueue`` carries only a job id (in-memory ``asyncio.Queue`` by default; Redis
  list optional). All state lives in the ``JobStore``.
* ``EventBus`` is an append-only per-job event log that backs the SSE endpoint;
  every event has an id, so a reconnecting client sends ``Last-Event-ID`` and only
  receives what it missed.
* ``JobService.process`` researches a job's tickers concurrently (bounded by
  ``ISRA_JOB_CONCURRENCY``) and saves each ticker's result as soon as it finishes,
  so partial results are visible while the job runs.

The Redis backends let API replicas and worker processes share jobs and events;
they deliver at-most-once (BRPOP) - fine for idempotent research, and documented
as a known trade-off in docs/ARCHITECTURE.md.
"""

from __future__ import annotations

import asyncio
import time
from collections import defaultdict
from collections.abc import AsyncIterator
from typing import Any, Protocol

import structlog
from redis.asyncio import Redis

from app.agent import ResearchAgent
from app.config import Settings
from app.data.base import DataUnavailable, normalise_ticker
from app.domain import CreateJobRequest, Job, JobEvent, JobStatus, ResearchResult, ResearchStatus
from app.observability import JOBS

log = structlog.get_logger()

TERMINAL_EVENTS = {"job.succeeded", "job.failed"}


class NotFoundError(Exception):
    pass


class InvalidJobError(ValueError):
    pass


# ----------------------------------------------------------------------------- queue


class JobQueue(Protocol):
    async def enqueue(self, job_id: str) -> None: ...
    async def consume(self, wait_seconds: float = 5.0) -> str | None: ...


class MemoryJobQueue:
    def __init__(self) -> None:
        self._q: asyncio.Queue[str] = asyncio.Queue()

    async def enqueue(self, job_id: str) -> None:
        await self._q.put(job_id)

    async def consume(self, wait_seconds: float = 5.0) -> str | None:
        try:
            return await asyncio.wait_for(self._q.get(), timeout=wait_seconds)
        except TimeoutError:
            return None


class RedisJobQueue:
    KEY = "isra:jobs:queue"

    def __init__(self, redis: Redis) -> None:
        self._r = redis

    async def enqueue(self, job_id: str) -> None:
        await self._r.lpush(self.KEY, job_id)

    async def consume(self, wait_seconds: float = 5.0) -> str | None:
        item: Any = await self._r.brpop([self.KEY], timeout=max(1, int(wait_seconds)))
        if not item:
            return None
        raw = item[1]
        return raw.decode() if isinstance(raw, bytes) else str(raw)


# ----------------------------------------------------------------------------- store


class JobStore(Protocol):
    async def save(self, job: Job) -> None: ...
    async def get(self, job_id: str) -> Job | None: ...


class MemoryJobStore:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}

    async def save(self, job: Job) -> None:
        self._jobs[job.id] = job.model_copy(deep=True)

    async def get(self, job_id: str) -> Job | None:
        job = self._jobs.get(job_id)
        return job.model_copy(deep=True) if job else None


class RedisJobStore:
    def __init__(self, redis: Redis, ttl_seconds: int = 7 * 86_400) -> None:
        self._r = redis
        self._ttl = ttl_seconds

    async def save(self, job: Job) -> None:
        await self._r.set(f"isra:job:{job.id}", job.model_dump_json(), ex=self._ttl)

    async def get(self, job_id: str) -> Job | None:
        raw = await self._r.get(f"isra:job:{job_id}")
        return Job.model_validate_json(raw) if raw else None


# ------------------------------------------------------------------------ event bus


class EventBus(Protocol):
    async def publish(self, event: JobEvent) -> JobEvent: ...

    def subscribe(
        self, job_id: str, last_id: str | None = None, idle_timeout: float = 15.0
    ) -> AsyncIterator[JobEvent | None]:
        """History after ``last_id`` first, then live events. Yields ``None`` after
        ``idle_timeout`` seconds without events so callers can send keep-alives."""
        ...


class MemoryEventBus:
    def __init__(self) -> None:
        self._events: dict[str, list[JobEvent]] = defaultdict(list)
        self._cond: asyncio.Condition | None = None

    def _condition(self) -> asyncio.Condition:
        if self._cond is None:  # created lazily inside the running loop
            self._cond = asyncio.Condition()
        return self._cond

    async def publish(self, event: JobEvent) -> JobEvent:
        cond = self._condition()
        async with cond:
            log_ = self._events[event.job_id]
            event = event.model_copy(update={"id": str(len(log_) + 1)})
            log_.append(event)
            cond.notify_all()
        return event

    def history(self, job_id: str) -> list[JobEvent]:
        return list(self._events.get(job_id, []))

    async def subscribe(
        self, job_id: str, last_id: str | None = None, idle_timeout: float = 15.0
    ) -> AsyncIterator[JobEvent | None]:
        position = int(last_id) if last_id and last_id.isdigit() else 0
        cond = self._condition()
        while True:
            events = self._events.get(job_id, [])
            if position < len(events):
                for event in events[position:]:
                    position += 1
                    yield event
                continue
            async with cond:
                if position >= len(self._events.get(job_id, [])):
                    try:
                        await asyncio.wait_for(cond.wait(), timeout=idle_timeout)
                    except TimeoutError:
                        yield None


class RedisEventBus:
    """One capped, expiring Redis Stream per job (``isra:events:{job_id}``)."""

    def __init__(self, redis: Redis, maxlen: int = 5_000, ttl_seconds: int = 86_400) -> None:
        self._r = redis
        self._maxlen = maxlen
        self._ttl = ttl_seconds

    async def publish(self, event: JobEvent) -> JobEvent:
        key = f"isra:events:{event.job_id}"
        event_id = await self._r.xadd(key, {"event": event.model_dump_json()}, maxlen=self._maxlen)
        await self._r.expire(key, self._ttl)
        return event.model_copy(update={"id": event_id.decode() if isinstance(event_id, bytes) else event_id})

    async def subscribe(
        self, job_id: str, last_id: str | None = None, idle_timeout: float = 15.0
    ) -> AsyncIterator[JobEvent | None]:
        cursor = last_id or "0-0"
        key = f"isra:events:{job_id}"
        while True:
            resp: Any = await self._r.xread({key: cursor}, count=100, block=int(idle_timeout * 1000))
            if not resp:
                yield None
                continue
            for msg_id, fields in resp[0][1]:
                cursor = msg_id.decode() if isinstance(msg_id, bytes) else msg_id
                raw = fields.get(b"event") or fields.get("event")
                try:
                    event = JobEvent.model_validate_json(raw)
                except ValueError:
                    continue
                yield event.model_copy(update={"id": cursor})


# --------------------------------------------------------------------------- service


class JobService:
    def __init__(
        self, settings: Settings, agent: ResearchAgent, store: JobStore, queue: JobQueue, events: EventBus
    ) -> None:
        self._settings = settings
        self._agent = agent
        self._store = store
        self._queue = queue
        self._events = events
        self._lock = asyncio.Lock()  # serialises read-modify-write of one job's results

    async def create(self, req: CreateJobRequest) -> Job:
        try:
            tickers = list(dict.fromkeys(normalise_ticker(t) for t in req.tickers))
        except DataUnavailable as exc:
            raise InvalidJobError(str(exc)) from exc
        if len(tickers) > self._settings.max_tickers_per_job:
            raise InvalidJobError(f"at most {self._settings.max_tickers_per_job} tickers per job")
        job = Job(tickers=tickers, question=" ".join(req.question.split()))
        await self._store.save(job)
        await self._publish(job.id, "job.queued", {"tickers": tickers})
        await self._queue.enqueue(job.id)
        JOBS.labels(JobStatus.QUEUED.value).inc()
        return job

    async def get(self, job_id: str) -> Job:
        job = await self._store.get(job_id)
        if job is None:
            raise NotFoundError(job_id)
        return job

    async def process(self, job_id: str) -> Job | None:
        job = await self._store.get(job_id)
        if job is None or job.status.terminal:
            return job
        job.status = JobStatus.RUNNING
        await self._store.save(job)
        await self._publish(job.id, "job.running", {"tickers": job.tickers})
        semaphore = asyncio.Semaphore(max(1, self._settings.job_concurrency))

        async def one(ticker: str) -> None:
            async with semaphore:
                async def forward(event_type: str, data: dict[str, Any]) -> None:
                    await self._publish(job_id, event_type, {"ticker": ticker, **data})

                await self._publish(job_id, "ticker.started", {"ticker": ticker})
                result = await self._agent.research(job.question, ticker, on_event=forward)
                async with self._lock:
                    current = await self._store.get(job_id) or job
                    current.results[ticker] = result
                    await self._store.save(current)
                await self._publish(job_id, "ticker.finished", {
                    "ticker": ticker, "status": result.status.value,
                    "validation_ok": result.validation.ok if result.validation else None,
                    "done": len(current.results), "total": len(job.tickers),
                })

        try:
            await asyncio.gather(*(one(t) for t in job.tickers))
            final = await self._store.get(job_id) or job
            all_failed = all(r.status == ResearchStatus.FAILED for r in final.results.values())
            final.status = JobStatus.FAILED if all_failed else JobStatus.SUCCEEDED
            if all_failed:
                final.error = "every ticker failed"
        except Exception as exc:  # noqa: BLE001 - record and surface, never lose the job silently
            log.exception("job_failed", job_id=job_id)
            final = await self._store.get(job_id) or job
            final.status = JobStatus.FAILED
            final.error = f"{type(exc).__name__}: {exc}"
        final.finished_at = time.time()
        await self._store.save(final)
        JOBS.labels(final.status.value).inc()
        await self._publish(job_id, f"job.{final.status.value}", final.summary())
        return final

    async def result(self, job_id: str, ticker: str) -> ResearchResult:
        job = await self.get(job_id)
        try:
            t = normalise_ticker(ticker)
        except DataUnavailable as exc:
            raise NotFoundError(ticker) from exc
        if t not in job.results:
            raise NotFoundError(f"{job_id}/{t}")
        return job.results[t]

    async def _publish(self, job_id: str, event_type: str, data: dict[str, Any]) -> None:
        try:
            await self._events.publish(JobEvent(job_id=job_id, type=event_type, data=data))
        except Exception:  # noqa: BLE001 - progress events must never break research
            log.exception("event_publish_failed", job_id=job_id, event=event_type)


async def run_worker(service: JobService, queue: JobQueue, stop: asyncio.Event, name: str = "worker") -> None:
    """Consume job ids until ``stop`` is set. Jobs run one at a time per worker;
    tickers within a job run concurrently."""
    log.info("worker_started", worker=name)
    while not stop.is_set():
        job_id = await queue.consume(wait_seconds=1.0)
        if job_id is None:
            continue
        try:
            await service.process(job_id)
        except Exception:  # noqa: BLE001
            log.exception("worker_job_crashed", job_id=job_id)
    log.info("worker_stopped", worker=name)
