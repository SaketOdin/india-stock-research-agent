"""NSE public-endpoint adapter (opt-in, best effort).

**Read before enabling.** NSE's website terms restrict automated access and the
JSON endpoints behind its quote pages are undocumented, unversioned and commonly
block non-browser clients. This adapter therefore:

* is off unless ``ISRA_DATA_SOURCES`` lists ``nse`` *and*
  ``ISRA_NSE_ACKNOWLEDGE_TERMS=true`` - you confirm you have checked the terms and
  robots.txt and that your use is permitted;
* identifies itself with an honest User-Agent, never sends hard-coded cookies or
  credentials, and does not try to work around blocking - a 401/403 becomes a
  ``DataUnavailable`` that points you to the CSV-export route;
* rate-limits itself (one request per ``ISRA_NSE_MIN_INTERVAL_SECONDS``, default 3s)
  and relies on the tool-result cache so repeated questions do not re-fetch;
* only implements the quote endpoint. Statements, shareholding and announcements
  come from licensed data vendors or the exchange's official filings; use the CSV
  adapter or plug in a vendor adapter for those.

For production use, a licensed market-data feed is the right answer.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any

import httpx

from app.data.base import DataUnavailable, normalise_ticker
from app.domain import Announcements, CompanyProfile, Financials, Quote, Shareholding


class RateLimiter:
    """At most one acquisition per ``min_interval`` seconds (process-wide)."""

    def __init__(self, min_interval: float, clock: Callable[[], float] = time.monotonic) -> None:
        self._min_interval = min_interval
        self._clock = clock
        self._last = float("-inf")
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self._lock:
            wait = self._last + self._min_interval - self._clock()
            if wait > 0:
                await asyncio.sleep(wait)
            self._last = self._clock()


class NsePublicMarketData:
    name = "nse"

    def __init__(
        self,
        base_url: str,
        user_agent: str,
        min_interval_seconds: float = 3.0,
        timeout_seconds: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url,
            headers={"User-Agent": user_agent, "Accept": "application/json"},
            timeout=timeout_seconds,
            transport=transport,
            follow_redirects=False,
        )
        self._limiter = RateLimiter(min_interval_seconds)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _get_json(self, path: str, params: dict[str, str]) -> dict[str, Any]:
        await self._limiter.acquire()
        try:
            resp = await self._client.get(path, params=params)
        except httpx.HTTPError as exc:
            raise DataUnavailable(f"NSE request failed: {type(exc).__name__}") from exc
        if resp.status_code in (401, 403):
            raise DataUnavailable(
                "NSE refused the request (automated access is restricted). Use a CSV export "
                "or a licensed data feed instead; this adapter does not bypass blocking."
            )
        if resp.status_code == 404:
            raise DataUnavailable(f"NSE has no data for {params}")
        if resp.status_code != 200:
            raise DataUnavailable(f"NSE returned HTTP {resp.status_code}")
        try:
            data: dict[str, Any] = resp.json()
        except ValueError as exc:
            raise DataUnavailable("NSE returned a non-JSON response") from exc
        return data

    async def _quote_payload(self, ticker: str) -> dict[str, Any]:
        return await self._get_json("/api/quote-equity", {"symbol": normalise_ticker(ticker)})

    async def list_tickers(self) -> list[str]:
        return []  # open universe: any valid symbol may be requested

    async def get_profile(self, ticker: str) -> CompanyProfile:
        data = await self._quote_payload(ticker)
        info = data.get("info") or {}
        meta = data.get("metadata") or {}
        sec = data.get("securityInfo") or {}
        return CompanyProfile(
            ticker=normalise_ticker(ticker),
            name=str(info.get("companyName") or normalise_ticker(ticker)),
            sector=str(meta.get("industry") or info.get("industry") or "Unknown"),
            shares_outstanding_cr=(
                round(float(sec["issuedSize"]) / 1e7, 4) if sec.get("issuedSize") else None
            ),
            source="NSE public quote endpoint",
            is_sample=False,
        )

    async def get_quote(self, ticker: str) -> Quote:
        data = await self._quote_payload(ticker)
        price_info = data.get("priceInfo") or {}
        if price_info.get("lastPrice") is None:
            raise DataUnavailable("NSE response had no lastPrice")
        intraday = price_info.get("intraDayHighLow") or {}
        week = price_info.get("weekHighLow") or {}
        meta = data.get("metadata") or {}

        def f(v: Any) -> float | None:
            return None if v in (None, "", "-") else float(v)

        return Quote(
            ticker=normalise_ticker(ticker),
            price=float(price_info["lastPrice"]),
            previous_close=f(price_info.get("previousClose")),
            day_high=f(intraday.get("max")),
            day_low=f(intraday.get("min")),
            week52_high=f(week.get("max")),
            week52_low=f(week.get("min")),
            as_of=str(meta.get("lastUpdateTime") or "unknown"),
            source="NSE public quote endpoint",
            is_sample=False,
        )

    async def get_financials(self, ticker: str) -> Financials:
        raise DataUnavailable("statements are not served by this adapter; use a CSV export or a licensed feed")

    async def get_shareholding(self, ticker: str) -> Shareholding:
        raise DataUnavailable("shareholding is not served by this adapter; use a CSV export or a licensed feed")

    async def get_announcements(self, ticker: str) -> Announcements:
        raise DataUnavailable("announcements are not served by this adapter; see the exchange filings page")

    async def get_reported_ratios(self, ticker: str) -> dict[str, float]:
        raise DataUnavailable("NSE quote endpoint carries no ratios in this adapter")
