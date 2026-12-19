"""Market-data port.

The agent's tools and the analytics depend only on ``MarketData``. Adapters:

* ``FixturesMarketData`` - bundled SAMPLE data (default; tests, demo, CI).
* ``ScreenerCsvMarketData`` - a screener.in / Trendlyne CSV export the user supplies.
* ``NsePublicMarketData`` - NSE public JSON endpoints (opt-in; ToS caveats in docs).
* ``CompositeMarketData`` - tries a configured chain of adapters in order.
"""

from __future__ import annotations

import re
from typing import Protocol

from app.domain import Announcements, CompanyProfile, Financials, Quote, Shareholding

TICKER_RE = re.compile(r"^[A-Z0-9&\-]{1,20}$")


class DataUnavailable(Exception):
    """The adapter does not have this data (unknown ticker, unsupported dataset,
    upstream refused). The message is shown to the model as a tool error."""


def normalise_ticker(raw: str) -> str:
    ticker = raw.strip().upper().removesuffix(".NS").removesuffix(".BO")
    if not TICKER_RE.match(ticker):
        raise DataUnavailable(f"invalid ticker symbol: {raw!r}")
    return ticker


class MarketData(Protocol):
    name: str

    async def list_tickers(self) -> list[str]: ...
    async def get_profile(self, ticker: str) -> CompanyProfile: ...
    async def get_quote(self, ticker: str) -> Quote: ...
    async def get_financials(self, ticker: str) -> Financials: ...
    async def get_shareholding(self, ticker: str) -> Shareholding: ...
    async def get_announcements(self, ticker: str) -> Announcements: ...
    async def get_reported_ratios(self, ticker: str) -> dict[str, float]:
        """Ratios as reported by the source itself (e.g. a screener export). Only
        used when statements are unavailable; always labelled as source-reported."""
        ...


class CompositeMarketData:
    """Tries each adapter in order; the first that has the data answers.

    Deliberately no implicit fallback to sample fixtures: mixing sample values into
    a note built from real data would be worse than failing. Fixtures are used only
    if the operator lists them in ``ISRA_DATA_SOURCES``.
    """

    def __init__(self, adapters: list[MarketData]) -> None:
        if not adapters:
            raise ValueError("at least one market-data adapter is required")
        self.adapters = adapters
        self.name = "+".join(a.name for a in adapters)

    async def list_tickers(self) -> list[str]:
        seen: dict[str, None] = {}
        for adapter in self.adapters:
            for t in await adapter.list_tickers():
                seen.setdefault(t, None)
        return list(seen)

    async def _first[T](self, op: str, ticker: str) -> T:
        errors: list[str] = []
        for adapter in self.adapters:
            try:
                result: T = await getattr(adapter, op)(ticker)
                return result
            except DataUnavailable as exc:
                errors.append(f"{adapter.name}: {exc}")
        raise DataUnavailable("; ".join(errors))

    async def get_profile(self, ticker: str) -> CompanyProfile:
        return await self._first("get_profile", ticker)

    async def get_quote(self, ticker: str) -> Quote:
        return await self._first("get_quote", ticker)

    async def get_financials(self, ticker: str) -> Financials:
        return await self._first("get_financials", ticker)

    async def get_shareholding(self, ticker: str) -> Shareholding:
        return await self._first("get_shareholding", ticker)

    async def get_announcements(self, ticker: str) -> Announcements:
        return await self._first("get_announcements", ticker)

    async def get_reported_ratios(self, ticker: str) -> dict[str, float]:
        return await self._first("get_reported_ratios", ticker)
