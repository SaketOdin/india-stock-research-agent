"""Structured logging and Prometheus metrics."""

from __future__ import annotations

import logging

import structlog
from prometheus_client import Counter, Histogram

REQUESTS = Counter("isra_http_requests_total", "HTTP requests", ["route", "method", "status"])
REQUEST_LATENCY = Histogram(
    "isra_http_request_seconds", "HTTP request latency", ["route"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 120),
)
RESEARCH = Counter("isra_research_total", "Research notes by final status", ["status"])
LLM_CALLS = Counter("isra_llm_calls_total", "LLM calls by stop reason", ["stop_reason"])
LLM_LATENCY = Histogram(
    "isra_llm_call_seconds", "Latency of one Messages API call", buckets=(0.5, 1, 2, 5, 10, 20, 60, 120)
)
TOKENS = Counter("isra_llm_tokens_total", "Tokens consumed", ["kind"])
TOOL_CALLS = Counter("isra_tool_calls_total", "Tool executions", ["tool", "outcome"])
CACHE_EVENTS = Counter("isra_tool_cache_total", "Tool-result cache lookups", ["tool", "result"])
CITATION_ISSUES = Counter("isra_citation_issues_total", "Validation issues found in notes", ["kind"])
ADVICE_DECLINED = Counter("isra_advice_requests_declined_total", "Advice-seeking requests redirected to facts")
JOBS = Counter("isra_jobs_total", "Background jobs reaching a status", ["status"])


def configure_logging(env: str) -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    renderer = (
        structlog.processors.JSONRenderer()
        if env == "prod"
        else structlog.dev.ConsoleRenderer(colors=False)
    )
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            renderer,
        ]
    )
