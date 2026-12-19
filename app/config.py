"""Typed configuration loaded from environment variables (12-factor)."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

Effort = Literal["low", "medium", "high", "xhigh", "max"]
DataSource = Literal["fixtures", "csv", "nse"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="ISRA_", extra="ignore")

    env: Literal["dev", "test", "prod"] = "dev"
    service_name: str = "india-stock-research-agent"

    # --- LLM. "demo" is a deterministic offline researcher so the whole stack runs
    # with no API key; "claude" calls the Messages API.
    llm_provider: Literal["claude", "demo"] = "demo"
    claude_model: str = "claude-opus-5-5"
    claude_effort: Effort = "medium"
    claude_max_tokens: int = 16000
    claude_server_fallback: bool = True

    # --- Agent limits
    max_steps: int = 8  # LLM calls per research note
    max_repairs: int = 1  # extra turns the model gets to fix citation / guardrail issues
    max_tool_calls: int = 24

    # --- Data layer. Comma-separated chain, tried in order; the first adapter that has
    # the data answers. Default is SAMPLE fixtures. Fixtures are never used as a silent
    # fallback for real sources unless you list them explicitly.
    data_sources: str = "fixtures"
    csv_path: str = ""  # screener.in / Trendlyne export (CSV)
    # NSE public endpoints are opt-in twice: list "nse" in data_sources AND acknowledge
    # that automated access may be restricted by NSE's terms of use (see docs).
    nse_acknowledge_terms: bool = False
    nse_base_url: str = "https://www.nseindia.com"
    nse_min_interval_seconds: float = 3.0  # polite rate limit: at most one request per interval
    nse_timeout_seconds: float = 10.0
    http_user_agent: str = "india-stock-research-agent/0.1 (research tool; low-volume)"

    # --- Tool-result cache (TTL seconds per tool)
    cache_backend: Literal["memory", "redis"] = "memory"
    ttl_quote_seconds: int = 60
    ttl_financials_seconds: int = 86_400
    ttl_shareholding_seconds: int = 86_400
    ttl_announcements_seconds: int = 900
    ttl_metrics_seconds: int = 3_600

    # --- Background jobs
    queue_backend: Literal["memory", "redis"] = "memory"
    job_store_backend: Literal["memory", "redis"] = "memory"
    events_backend: Literal["memory", "redis"] = "memory"
    redis_url: str = "redis://localhost:6379/0"
    job_concurrency: int = 3  # tickers researched in parallel within one job
    max_tickers_per_job: int = 20

    # Comma-separated API keys accepted in the X-API-Key header. In production these
    # come from a secrets manager.
    api_keys: str = Field(default="dev-key")

    def api_key_set(self) -> set[str]:
        return {k.strip() for k in self.api_keys.split(",") if k.strip()}

    def source_chain(self) -> list[str]:
        return [s.strip().lower() for s in self.data_sources.split(",") if s.strip()]

    def tool_ttls(self) -> dict[str, int]:
        return {
            "get_quote": self.ttl_quote_seconds,
            "get_financials": self.ttl_financials_seconds,
            "get_shareholding": self.ttl_shareholding_seconds,
            "get_announcements": self.ttl_announcements_seconds,
            "compute_metrics": self.ttl_metrics_seconds,
            "compare_peers": self.ttl_metrics_seconds,
        }


@lru_cache
def get_settings() -> Settings:
    return Settings()
