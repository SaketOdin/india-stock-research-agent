"""Fixtures adapter: bundled SAMPLE data for a handful of NSE tickers.

Every value in ``sample/market_sample.json`` is illustrative - approximate or
invented - and every object this adapter returns has ``is_sample=True``. It exists
so tests, the eval gate and the demo are deterministic and need no network.
``DEMOINFRA`` is a fictional company used to exercise pledge flags and
prompt-injection handling without attributing those traits to a real issuer.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.data.base import DataUnavailable, normalise_ticker
from app.domain import (
    Announcement,
    Announcements,
    AnnualFinancials,
    CompanyProfile,
    Financials,
    NewsItem,
    QuarterlyResult,
    Quote,
    Shareholding,
    ShareholdingQuarter,
)

SAMPLE_FILE = Path(__file__).resolve().parent / "sample" / "market_sample.json"
SOURCE = "fixtures (SAMPLE)"


class FixturesMarketData:
    name = "fixtures"

    def __init__(self, path: Path = SAMPLE_FILE) -> None:
        doc = json.loads(path.read_text(encoding="utf-8"))
        self.as_of: str = doc["as_of"]
        self._companies: dict[str, dict[str, Any]] = doc["companies"]

    def _company(self, ticker: str) -> dict[str, Any]:
        t = normalise_ticker(ticker)
        if t not in self._companies:
            raise DataUnavailable(f"no sample data for {t}; sample tickers: {', '.join(self._companies)}")
        return self._companies[t]

    async def list_tickers(self) -> list[str]:
        return list(self._companies)

    async def get_profile(self, ticker: str) -> CompanyProfile:
        c = self._company(ticker)
        return CompanyProfile(ticker=normalise_ticker(ticker), source=SOURCE, is_sample=True, **c["profile"])

    async def get_quote(self, ticker: str) -> Quote:
        c = self._company(ticker)
        return Quote(ticker=normalise_ticker(ticker), as_of=self.as_of, source=SOURCE, is_sample=True, **c["quote"])

    async def get_financials(self, ticker: str) -> Financials:
        c = self._company(ticker)
        return Financials(
            ticker=normalise_ticker(ticker),
            source=SOURCE,
            is_sample=True,
            annual=[AnnualFinancials(**row) for row in c["annual"]],
            quarterly=[QuarterlyResult(**row) for row in c["quarterly"]],
        )

    async def get_shareholding(self, ticker: str) -> Shareholding:
        c = self._company(ticker)
        return Shareholding(
            ticker=normalise_ticker(ticker),
            source=SOURCE,
            is_sample=True,
            quarters=[ShareholdingQuarter(**row) for row in c["shareholding"]],
        )

    async def get_announcements(self, ticker: str) -> Announcements:
        c = self._company(ticker)
        return Announcements(
            ticker=normalise_ticker(ticker),
            source=SOURCE,
            is_sample=True,
            announcements=[Announcement(**a) for a in c["announcements"]],
            news=[NewsItem(**n) for n in c["news"]],
        )

    async def get_reported_ratios(self, ticker: str) -> dict[str, float]:
        raise DataUnavailable("fixtures carry full statements; ratios are computed, not reported")
