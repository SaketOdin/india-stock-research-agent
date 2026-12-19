"""HTTP routes: research, background jobs with SSE progress, deterministic metrics."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import PlainTextResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from app.container import Container
from app.domain import DISCLAIMER, CreateJobRequest, JobEvent, ResearchResult
from app.jobs import TERMINAL_EVENTS, InvalidJobError, NotFoundError

router = APIRouter(prefix="/v1")


def get_container(request: Request) -> Container:
    container: Container = request.app.state.container
    return container


ContainerDep = Annotated[Container, Depends(get_container)]


def require_api_key(container: ContainerDep, x_api_key: Annotated[str | None, Header()] = None) -> None:
    if x_api_key is None or x_api_key not in container.settings.api_key_set():
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing or invalid X-API-Key")


AuthDep = Depends(require_api_key)


class ResearchRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2_000)
    ticker: str | None = Field(default=None, description="NSE symbol; inferred from the question if omitted")


def _note_response(result: ResearchResult, fmt: str) -> Response:
    if fmt == "markdown":
        return PlainTextResponse(result.markdown, media_type="text/markdown")
    return Response(result.model_dump_json(), media_type="application/json")


@router.get("/tickers", dependencies=[AuthDep])
async def list_tickers(container: ContainerDep) -> dict[str, Any]:
    return {"source": container.data.name, "tickers": await container.data.list_tickers()}


@router.get("/tools", dependencies=[AuthDep])
async def list_tools(container: ContainerDep) -> list[dict[str, Any]]:
    return container.tools.api_definitions()


@router.get("/companies/{ticker}/metrics", dependencies=[AuthDep])
async def company_metrics(container: ContainerDep, ticker: str) -> dict[str, Any]:
    """Deterministic analytics for one company - no LLM involved."""
    outcome = await container.tools.execute("compute_metrics", {"ticker": ticker})
    if outcome.is_error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, outcome.payload["error"])
    return {**outcome.payload, "disclaimer": DISCLAIMER}


@router.get("/peers", dependencies=[AuthDep])
async def peers(container: ContainerDep, tickers: Annotated[str, Query(description="Comma-separated")]) -> Any:
    outcome = await container.tools.execute("compare_peers", {"tickers": [t for t in tickers.split(",") if t]})
    if outcome.is_error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, outcome.payload["error"])
    return {**outcome.payload, "disclaimer": DISCLAIMER}


@router.post("/research", dependencies=[AuthDep])
async def research(
    container: ContainerDep, body: ResearchRequest, format: Literal["json", "markdown"] = "json"
) -> Response:
    """Research one company synchronously and return a cited, validated note."""
    result = await container.agent.research(body.question, body.ticker)
    return _note_response(result, format)


@router.post("/jobs", status_code=status.HTTP_202_ACCEPTED, dependencies=[AuthDep])
async def create_job(container: ContainerDep, body: CreateJobRequest) -> dict[str, Any]:
    """Queue background research for up to ``ISRA_MAX_TICKERS_PER_JOB`` tickers."""
    try:
        job = await container.jobs.create(body)
    except InvalidJobError as exc:
        raise HTTPException(422, str(exc)) from exc
    return job.summary()


@router.get("/jobs/{job_id}", dependencies=[AuthDep])
async def get_job(container: ContainerDep, job_id: str) -> dict[str, Any]:
    try:
        return (await container.jobs.get(job_id)).summary()
    except NotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "job not found") from exc


@router.get("/jobs/{job_id}/notes/{ticker}", dependencies=[AuthDep])
async def get_job_note(
    container: ContainerDep, job_id: str, ticker: str, format: Literal["json", "markdown"] = "json"
) -> Response:
    try:
        return _note_response(await container.jobs.result(job_id, ticker), format)
    except NotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "note not found (job unknown or ticker not done)") from exc


def _sse(event: JobEvent) -> str:
    return f"id: {event.id}\nevent: {event.type}\ndata: {json.dumps(event.model_dump(mode='json'))}\n\n"


@router.get("/jobs/{job_id}/events", dependencies=[AuthDep])
async def job_events(
    container: ContainerDep, job_id: str, last_event_id: Annotated[str | None, Header()] = None
) -> StreamingResponse:
    """Server-Sent Events: replays history, then streams live progress until the job
    finishes. Reconnect with ``Last-Event-ID`` to resume."""
    try:
        await container.jobs.get(job_id)
    except NotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "job not found") from exc

    async def gen() -> AsyncIterator[str]:
        yield "retry: 3000\n\n"
        async for event in container.events.subscribe(job_id, last_event_id):
            if event is None:
                job = await container.store.get(job_id)
                if job is None or job.status.terminal:
                    return
                yield ": keep-alive\n\n"
                continue
            yield _sse(event)
            if event.type in TERMINAL_EVENTS:
                return

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/data/csv", dependencies=[AuthDep])
async def upload_csv(container: ContainerDep, request: Request) -> dict[str, Any]:
    """Load a screener.in / Trendlyne CSV export (raw ``text/csv`` body, max 5 MB).
    Requires ``csv`` in ``ISRA_DATA_SOURCES``."""
    if container.csv is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "CSV source not enabled; add 'csv' to ISRA_DATA_SOURCES")
    body = await request.body()
    if len(body) > 5_000_000:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "CSV larger than 5 MB")
    try:
        loaded = container.csv.load_text(body.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise HTTPException(422, f"could not parse CSV: {exc}") from exc
    await container.cache.clear()  # cached tool results may predate the new export
    return {"loaded": loaded, "tickers": await container.csv.list_tickers()}
