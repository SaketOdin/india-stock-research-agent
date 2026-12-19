from __future__ import annotations

import json
from typing import Any

import pytest

from app.config import Settings
from app.container import Container, build_container
from app.data import FixturesMarketData
from app.llm import LLM, ScriptedTurn, text_turn


def make_settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = dict(
        env="test",
        llm_provider="demo",
        data_sources="fixtures",
        queue_backend="memory",
        job_store_backend="memory",
        events_backend="memory",
        cache_backend="memory",
        api_keys="test-key",
        job_concurrency=3,
    )
    base.update(overrides)
    return Settings(**base)


def make_container(llm: LLM | None = None, **overrides: Any) -> Container:
    return build_container(make_settings(**overrides), llm=llm)


def note_turn(note: dict[str, Any], turn: int) -> ScriptedTurn:
    return text_turn(json.dumps(note), turn)


def note(summary: list[dict[str, Any]], ticker: str = "TCS", **extra: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "ticker": ticker,
        "company": "Tata Consultancy Services Ltd",
        "headline": "Factual summary.",
        "advice_request_declined": False,
        "summary": summary,
        "sections": [],
        "risks": [],
    }
    base.update(extra)
    return base


@pytest.fixture
def settings() -> Settings:
    return make_settings()


@pytest.fixture
def fixtures_data() -> FixturesMarketData:
    return FixturesMarketData()
