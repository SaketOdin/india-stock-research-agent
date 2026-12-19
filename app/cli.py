"""Command-line interface.

    isra tickers                          list tickers in the configured data source
    isra metrics TCS                      deterministic metrics (no LLM)
    isra peers TCS INFY                   peer comparison (no LLM)
    isra research TCS -q "..." [--json]   one cited research note
    isra batch TCS INFY ITC               background job with live progress
    isra serve                            run the HTTP API

Uses ``ISRA_*`` settings (default: SAMPLE fixtures + the offline demo LLM).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from typing import Any

import structlog

from app.config import Settings, get_settings
from app.container import build_container
from app.domain import DISCLAIMER, CreateJobRequest, JobEvent
from app.jobs import MemoryEventBus


def _quiet() -> None:
    logging.basicConfig(level=logging.WARNING)
    structlog.configure(wrapper_class=structlog.make_filtering_bound_logger(logging.WARNING))


async def _tool(settings: Settings, name: str, args: dict[str, Any]) -> int:
    container = build_container(settings)
    try:
        outcome = await container.tools.execute(name, args)
        print(json.dumps(outcome.payload, indent=2, ensure_ascii=False))
        print(f"\n{DISCLAIMER}", file=sys.stderr)
        return 1 if outcome.is_error else 0
    finally:
        await container.close()


async def _research(settings: Settings, ticker: str | None, question: str, as_json: bool) -> int:
    container = build_container(settings)
    try:
        result = await container.agent.research(question, ticker)
        print(result.model_dump_json(indent=2) if as_json else result.markdown)
        return 0 if result.status.value in ("completed", "declined") else 2
    finally:
        await container.close()


async def _batch(settings: Settings, tickers: list[str], question: str | None) -> int:
    container = build_container(settings)
    try:
        req = CreateJobRequest(tickers=tickers, **({"question": question} if question else {}))
        job = await container.jobs.create(req)
        print(f"job {job.id} queued for {', '.join(job.tickers)}")

        async def follow() -> None:
            assert isinstance(container.events, MemoryEventBus)
            async for event in container.events.subscribe(job.id, idle_timeout=0.5):
                if event is None:
                    continue
                _print_event(event)
                if event.type in ("job.succeeded", "job.failed"):
                    return

        follower = asyncio.create_task(follow())
        await container.queue.consume(wait_seconds=1.0)  # take our own job off the in-memory queue
        final = await container.jobs.process(job.id)
        await follower
        if final is None:
            return 2
        for t, r in final.results.items():
            v = r.validation
            check = f"{v.numbers_matched}/{v.numbers_checked} figures matched" if v else "-"
            print(f"  {t:<10} {r.status.value:<13} {check}")
        print(f"\n{DISCLAIMER}")
        return 0 if final.status.value == "succeeded" else 2
    finally:
        await container.close()


def _print_event(event: JobEvent) -> None:
    d = event.data
    if event.type == "tool.called":
        flag = " (cached)" if d.get("cached") else (" (error)" if d.get("is_error") else "")
        print(f"  [{d['ticker']}] {d['id']} {d['tool']}{flag}")
    elif event.type == "ticker.finished":
        print(f"  [{d['ticker']}] finished: {d['status']} ({d['done']}/{d['total']})")
    elif event.type in ("job.running", "job.succeeded", "job.failed", "validation"):
        extra = f" [{d.get('ticker')}] ok={d.get('ok')} issues={d.get('issues')}" if event.type == "validation" else ""
        print(f"{event.type}{extra}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="isra", description="India stock research agent (not investment advice)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("tickers")
    p = sub.add_parser("metrics")
    p.add_argument("ticker")
    p = sub.add_parser("peers")
    p.add_argument("tickers", nargs="+")
    p = sub.add_parser("research")
    p.add_argument("ticker", nargs="?")
    p.add_argument("-q", "--question", default="Give me a factual overview of financial performance, ownership "
                                               "trends and recent announcements.")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("batch")
    p.add_argument("tickers", nargs="+")
    p.add_argument("-q", "--question")
    p = sub.add_parser("serve")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)

    if args.cmd == "serve":
        import uvicorn

        uvicorn.run("app.main:app", host=args.host, port=args.port)
        return 0

    _quiet()
    settings = get_settings()
    if args.cmd == "tickers":
        async def tickers() -> int:
            container = build_container(settings)
            print("\n".join(await container.data.list_tickers()))
            await container.close()
            return 0

        return asyncio.run(tickers())
    if args.cmd == "metrics":
        return asyncio.run(_tool(settings, "compute_metrics", {"ticker": args.ticker}))
    if args.cmd == "peers":
        return asyncio.run(_tool(settings, "compare_peers", {"tickers": args.tickers}))
    if args.cmd == "research":
        return asyncio.run(_research(settings, args.ticker, args.question, args.json))
    if args.cmd == "batch":
        if settings.queue_backend != "memory" or settings.events_backend != "memory":
            print("batch runs in-process; use the API (POST /v1/jobs) with Redis backends", file=sys.stderr)
            return 2
        return asyncio.run(_batch(settings, args.tickers, args.question))
    return 2


if __name__ == "__main__":
    sys.exit(main())
