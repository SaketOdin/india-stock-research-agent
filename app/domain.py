"""Domain models: market data, research notes, jobs and events.

Monetary values are in INR; statement figures are in INR crore (1 crore = 10 million),
the unit Indian filings and screener exports use. Every market-data object carries
its ``source`` and an ``is_sample`` flag so sample values can never be mistaken for
real ones further down the pipeline.
"""

from __future__ import annotations

import time
import uuid
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

SAMPLE_NOTICE = "SAMPLE DATA - illustrative values for demos and tests, not real market data."

DISCLAIMER = (
    "This note is an automated research summary for educational purposes. It is NOT investment "
    "advice, a recommendation, or an offer to buy or sell any security. It contains no price "
    "targets or buy/sell/hold ratings. Figures may be incomplete, delayed or wrong; verify them "
    "against the company's exchange filings and consult a SEBI-registered investment adviser "
    "before making any investment decision."
)


# ------------------------------------------------------------------- market data


class Sourced(BaseModel):
    source: str
    is_sample: bool


class CompanyProfile(Sourced):
    ticker: str
    name: str
    exchange: str = "NSE"
    sector: str
    industry: str = ""
    shares_outstanding_cr: float | None = None  # crore shares
    aliases: list[str] = Field(default_factory=list)


class Quote(Sourced):
    ticker: str
    price: float
    previous_close: float | None = None
    day_high: float | None = None
    day_low: float | None = None
    week52_high: float | None = None
    week52_low: float | None = None
    as_of: str


class AnnualFinancials(BaseModel):
    fiscal_year: str  # e.g. "FY2026" (April 2025 - March 2026)
    revenue: float
    ebitda: float | None = None
    ebit: float | None = None
    net_profit: float
    total_equity: float
    total_debt: float


class QuarterlyResult(BaseModel):
    quarter: str  # e.g. "Sep-2026"
    revenue: float
    net_profit: float


class Financials(Sourced):
    ticker: str
    currency_unit: str = "INR crore"
    annual: list[AnnualFinancials]  # oldest first
    quarterly: list[QuarterlyResult]  # oldest first


class ShareholdingQuarter(BaseModel):
    quarter: str
    promoter_pct: float
    fii_pct: float
    dii_pct: float
    public_pct: float
    promoter_pledged_pct: float = 0.0  # % of promoter holding that is pledged


class Shareholding(Sourced):
    ticker: str
    quarters: list[ShareholdingQuarter]  # oldest first


class Announcement(BaseModel):
    date: str
    category: str
    headline: str


class NewsItem(BaseModel):
    date: str
    source_name: str
    headline: str


class Announcements(Sourced):
    ticker: str
    announcements: list[Announcement]
    news: list[NewsItem]


class CompanyData(BaseModel):
    """Everything the analytics need about one company."""

    profile: CompanyProfile
    quote: Quote
    financials: Financials
    shareholding: Shareholding


# ---------------------------------------------------------------- research notes


class Claim(BaseModel):
    text: str
    citations: list[str] = Field(default_factory=list)  # tool-result ids, e.g. ["T2", "T5"]


class NoteSection(BaseModel):
    title: str
    claims: list[Claim]


class ResearchNote(BaseModel):
    """What the model writes (constrained by ``output_config.format``)."""

    ticker: str
    company: str
    headline: str
    advice_request_declined: bool
    summary: list[Claim]
    sections: list[NoteSection]
    risks: list[Claim]


class ValidationIssue(BaseModel):
    kind: str  # uncited_number | unknown_citation | number_not_in_sources | advice_language
    location: str  # e.g. "summary[0]" / "sections[1].claims[2]"
    detail: str
    number: str | None = None


class ValidationReport(BaseModel):
    ok: bool
    numbers_checked: int
    numbers_matched: int
    issues: list[ValidationIssue] = Field(default_factory=list)

    @property
    def faithfulness(self) -> float:
        return 1.0 if self.numbers_checked == 0 else self.numbers_matched / self.numbers_checked


class ToolRecord(BaseModel):
    id: str  # citation id
    tool: str
    input: dict[str, Any]
    is_error: bool = False
    cached: bool = False
    output: Any = None  # parsed JSON payload the model saw


class ResearchStatus(StrEnum):
    COMPLETED = "completed"  # note passed citation + guardrail validation
    NEEDS_REVIEW = "needs_review"  # note produced but validation flagged issues
    DECLINED = "declined"  # advice request with nothing factual to redirect to
    FAILED = "failed"


class ResearchResult(BaseModel):
    ticker: str | None
    question: str
    status: ResearchStatus
    advice_request_declined: bool = False
    scope_notice: str | None = None
    note: ResearchNote | None = None
    validation: ValidationReport | None = None
    tool_calls: list[ToolRecord] = Field(default_factory=list)
    sample_data: bool = False
    disclaimer: str = DISCLAIMER
    model: str = ""
    steps: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    error: str | None = None
    markdown: str = ""


# -------------------------------------------------------------------------- jobs


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"  # every ticker produced a result (some may need review)
    FAILED = "failed"

    @property
    def terminal(self) -> bool:
        return self in (JobStatus.SUCCEEDED, JobStatus.FAILED)


class CreateJobRequest(BaseModel):
    tickers: list[str] = Field(min_length=1)
    question: str = "Give me a factual overview: financial performance, ownership trends and recent announcements."


class Job(BaseModel):
    id: str = Field(default_factory=lambda: f"job_{uuid.uuid4().hex[:16]}")
    status: JobStatus = JobStatus.QUEUED
    tickers: list[str]
    question: str
    created_at: float = Field(default_factory=time.time)
    finished_at: float | None = None
    results: dict[str, ResearchResult] = Field(default_factory=dict)
    error: str | None = None

    def summary(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "status": self.status.value,
            "tickers": self.tickers,
            "question": self.question,
            "created_at": self.created_at,
            "finished_at": self.finished_at,
            "error": self.error,
            "results": {
                t: {
                    "status": r.status.value,
                    "validation_ok": r.validation.ok if r.validation else None,
                    "issues": len(r.validation.issues) if r.validation else 0,
                    "error": r.error,
                }
                for t, r in self.results.items()
            },
        }


class JobEvent(BaseModel):
    id: str = ""
    job_id: str
    type: str
    data: dict[str, Any] = Field(default_factory=dict)
    ts: float = Field(default_factory=time.time)
