from __future__ import annotations

import pytest

from app.cache import MemoryTTLCache
from app.domain import CreateJobRequest, JobStatus, ResearchStatus
from app.jobs import MemoryEventBus
from app.llm import DemoLLM
from tests.conftest import make_container


async def test_job_researches_tickers_and_reuses_cached_tool_results() -> None:
    c = make_container(DemoLLM())
    job = await c.jobs.create(CreateJobRequest(tickers=["TCS", "WIPRO"]))
    final = await c.jobs.process(job.id)
    assert final is not None and final.status == JobStatus.SUCCEEDED
    assert final.results["TCS"].status == ResearchStatus.COMPLETED
    # WIPRO is not in the sample data: every tool errors, so the note can't be "completed"
    assert final.results["WIPRO"].status == ResearchStatus.NEEDS_REVIEW
    assert final.finished_at is not None

    again = await c.jobs.create(CreateJobRequest(tickers=["TCS"]))
    second = await c.jobs.process(again.id)
    assert second is not None
    assert all(r.cached for r in second.results["TCS"].tool_calls)
    assert isinstance(c.cache, MemoryTTLCache) and c.cache.hits >= 5

    assert isinstance(c.events, MemoryEventBus)
    types = [e.type for e in c.events.history(job.id)]
    assert types[:2] == ["job.queued", "job.running"] and types[-1] == "job.succeeded"


async def test_processing_twice_is_a_no_op() -> None:
    c = make_container(DemoLLM())
    job = await c.jobs.create(CreateJobRequest(tickers=["ITC"]))
    first = await c.jobs.process(job.id)
    second = await c.jobs.process(job.id)
    assert first is not None and second is not None and second.finished_at == first.finished_at


async def test_mcp_server_exposes_the_same_tools() -> None:
    pytest.importorskip("mcp")
    from app.mcp_server import build_server

    c = make_container()
    server = build_server(c.tools)
    names = sorted(t.name for t in await server.list_tools())
    assert names == sorted(c.tools.names)
    result = await server.call_tool("compute_metrics", {"ticker": "TCS"})
    assert "61.13" in str(result)
