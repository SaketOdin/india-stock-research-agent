"""Data adapters. No network: the NSE adapter is exercised through httpx.MockTransport."""

from __future__ import annotations

import json
import time
from pathlib import Path

import httpx
import pytest

from app.cache import MemoryTTLCache
from app.container import ConfigError, build_data
from app.data import (
    CompositeMarketData,
    DataUnavailable,
    FixturesMarketData,
    NsePublicMarketData,
    ScreenerCsvMarketData,
    normalise_ticker,
)
from app.data.nse import RateLimiter
from app.tools import ToolRegistry
from tests.conftest import make_settings

EXAMPLE_CSV = Path(__file__).resolve().parents[1] / "examples" / "screener_export_SAMPLE.csv"


def test_normalise_ticker() -> None:
    assert normalise_ticker(" tcs.ns ") == "TCS"
    assert normalise_ticker("M&M") == "M&M"
    with pytest.raises(DataUnavailable):
        normalise_ticker("../../etc/passwd")


async def test_fixtures_are_labelled_sample(fixtures_data: FixturesMarketData) -> None:
    assert await fixtures_data.list_tickers() == ["TCS", "INFY", "RELIANCE", "HDFCBANK", "ITC", "DEMOINFRA"]
    quote = await fixtures_data.get_quote("tcs")
    assert quote.is_sample and "SAMPLE" in quote.source
    sh = await fixtures_data.get_shareholding("INFY")
    assert len(sh.quarters) == 4
    for q in sh.quarters:
        assert round(q.promoter_pct + q.fii_pct + q.dii_pct + q.public_pct, 2) == 100.0
    fin = await fixtures_data.get_financials("ITC")
    assert len(fin.annual) == 5 and len(fin.quarterly) == 5
    with pytest.raises(DataUnavailable, match="no sample data"):
        await fixtures_data.get_quote("WIPRO")


def test_sample_file_has_notice() -> None:
    doc = json.loads((Path(__file__).resolve().parents[1] / "app/data/sample/market_sample.json").read_text())
    assert "SAMPLE DATA" in doc["_notice"] and "NOT real" in doc["_notice"]


async def test_csv_adapter_parses_screener_export() -> None:
    csv = ScreenerCsvMarketData.from_path(str(EXAMPLE_CSV))
    assert await csv.list_tickers() == ["SAMPLEA", "SAMPLEB"]
    quote = await csv.get_quote("SAMPLEA")
    assert quote.price == 1250.5 and quote.is_sample is False
    profile = await csv.get_profile("SAMPLEA")
    assert profile.shares_outstanding_cr == 20.0  # 25010 / 1250.5
    assert profile.sector == "Capital Goods"
    sh = await csv.get_shareholding("SAMPLEB")
    assert sh.quarters[0].promoter_pledged_pct == 14.5
    assert sh.quarters[0].public_pct == 28.5  # 100 - 61.0 - 4.2 - 6.3
    assert await csv.get_reported_ratios("SAMPLEB") == {
        "pe": 35.9, "roce_pct": 11.4, "roe_pct": 9.8, "debt_to_equity": 1.2, "market_cap_cr": 6200.0}
    with pytest.raises(DataUnavailable, match="no multi-year statements"):
        await csv.get_financials("SAMPLEA")


async def test_csv_adapter_trendlyne_headers() -> None:
    text = ("Stock,NSE Code,Current Price,Market Capitalization,PE TTM Price to Earnings,"
            "Promoter holding latest %,FII holding current Qtr %,DII holding current Qtr %\n"
            "Sample Gamma,SAMPLEG,99.5,995,12.1,40,10,5\n")
    csv = ScreenerCsvMarketData(text)
    assert (await csv.get_quote("SAMPLEG")).price == 99.5
    assert (await csv.get_reported_ratios("SAMPLEG"))["pe"] == 12.1


def test_csv_without_ticker_column_is_rejected() -> None:
    with pytest.raises(ValueError, match="ticker column"):
        ScreenerCsvMarketData("Name,CMP\nX,1\n")


async def test_metrics_fall_back_to_source_reported_ratios_for_csv() -> None:
    registry = ToolRegistry(ScreenerCsvMarketData.from_path(str(EXAMPLE_CSV)), MemoryTTLCache(), {})
    outcome = await registry.execute("compute_metrics", {"ticker": "SAMPLEB"})
    assert not outcome.is_error
    assert outcome.payload["reported_by_source"]["roce_pct"] == 11.4
    assert "not computed by this tool" in outcome.payload["note"]
    assert "data_notice" not in outcome.payload  # not sample-labelled: it is the user's own export


NSE_PAYLOAD = {
    "info": {"companyName": "Example Co", "industry": "Software"},
    "metadata": {"lastUpdateTime": "18-Dec-2026 15:30:00", "industry": "Software"},
    "securityInfo": {"issuedSize": 3618000000},
    "priceInfo": {"lastPrice": 3850.5, "previousClose": 3822.0, "intraDayHighLow": {"min": 3800, "max": 3870},
                  "weekHighLow": {"min": 3300, "max": 4300}},
}


def _nse(handler: httpx.MockTransport) -> NsePublicMarketData:
    return NsePublicMarketData("https://nse.test", "test-agent", min_interval_seconds=0, transport=handler)


async def test_nse_quote_parsing_sends_no_cookies() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=NSE_PAYLOAD)

    nse = _nse(httpx.MockTransport(handler))
    quote = await nse.get_quote("TCS")
    profile = await nse.get_profile("TCS")
    await nse.aclose()
    assert quote.price == 3850.5 and quote.week52_high == 4300 and quote.is_sample is False
    assert profile.shares_outstanding_cr == 361.8  # 3,618,000,000 / 1e7
    assert seen[0].url.params["symbol"] == "TCS"
    assert seen[0].headers["user-agent"] == "test-agent"
    assert "cookie" not in seen[0].headers


async def test_nse_blocking_is_reported_not_bypassed() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(403, text="Access Denied")

    nse = _nse(httpx.MockTransport(handler))
    with pytest.raises(DataUnavailable, match="does not bypass"):
        await nse.get_quote("TCS")
    await nse.aclose()
    assert calls == 1  # no retry storm, no cookie dance
    with pytest.raises(DataUnavailable):
        await nse.get_financials("TCS")


async def test_rate_limiter_spaces_requests() -> None:
    limiter = RateLimiter(0.05)
    start = time.monotonic()
    for _ in range(3):
        await limiter.acquire()
    assert time.monotonic() - start >= 0.09  # two waits of ~0.05s


async def test_composite_tries_adapters_in_order_without_sample_fallback() -> None:
    csv = ScreenerCsvMarketData.from_path(str(EXAMPLE_CSV))
    composite = CompositeMarketData([csv, FixturesMarketData()])
    assert (await composite.get_quote("SAMPLEA")).is_sample is False
    assert (await composite.get_financials("TCS")).is_sample is True  # only because fixtures were listed
    only_csv = CompositeMarketData([csv, ScreenerCsvMarketData()])
    with pytest.raises(DataUnavailable, match="csv:"):
        await only_csv.get_financials("TCS")


def test_nse_requires_explicit_terms_acknowledgement() -> None:
    with pytest.raises(ConfigError, match="ACKNOWLEDGE_TERMS"):
        build_data(make_settings(data_sources="nse"))
    data, _, closers = build_data(make_settings(data_sources="csv,nse", nse_acknowledge_terms=True))
    assert data.name == "csv+nse" and len(closers) == 1


def test_unknown_source_rejected() -> None:
    with pytest.raises(ConfigError, match="unknown data source"):
        build_data(make_settings(data_sources="yahoo"))
