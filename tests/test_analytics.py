"""Analytics against hand-computed values. Each expected number has its arithmetic
in a comment so a reviewer can check it without running code."""

from __future__ import annotations

import pytest

from app import analytics as a
from app.data import FixturesMarketData
from app.domain import CompanyData, QuarterlyResult, ShareholdingQuarter


def test_roce_and_roe() -> None:
    assert a.roce(65_100, 98_200, 8_300) == 61.13  # 65100 / 106500 = 0.611267
    assert a.roe(50_800, 98_200) == 51.73  # 50800 / 98200 = 0.517312
    assert a.roce(None, 100, 0) is None
    assert a.roce(10, 0, 0) is None  # no capital employed
    assert a.roe(10, -5) is None  # negative equity -> undefined


def test_cagr() -> None:
    assert a.cagr(100, 121, 2) == 10.0  # 1.21 ** 0.5 = 1.1
    assert a.cagr(100, 100, 3) == 0.0
    assert a.cagr(200, 100, 1) == -50.0
    assert a.cagr(0, 100, 2) is None
    assert a.cagr(-10, 100, 2) is None
    assert a.cagr(100, 120, 0) is None


def test_leverage_and_valuation() -> None:
    assert a.debt_to_equity(50, 200) == 0.25
    assert a.debt_to_equity(5, 0) is None
    assert a.market_cap_cr(3_850, 361.8) == 1_392_930.0  # 3850 * 361.8
    assert a.market_cap_cr(100, None) is None
    assert a.ttm_sum([1, 2, 3, 4, 5]) == 14  # last four: 2+3+4+5
    assert a.ttm_sum([1, 2, 3]) is None
    assert a.eps(50_464, 361.8) == 139.48  # 50464 / 361.8 = 139.4804
    assert a.pe_ratio(3_850, 139.48) == 27.6  # 3850 / 139.48 = 27.6025
    assert a.pe_ratio(100, -2) is None  # loss-making: P/E undefined
    assert a.price_to_book(1_000, 400) == 2.5
    assert a.pct_change(64_259, 67_200) == 4.58  # 2941 / 64259 = 0.045768


def test_yoy_needs_five_quarters() -> None:
    qs = [QuarterlyResult(quarter=f"Q{i}", revenue=100 + i, net_profit=10) for i in range(5)]
    assert a.yoy_latest_quarter(qs, "revenue") == 4.0  # 104 vs 100
    assert a.yoy_latest_quarter(qs[:4], "revenue") is None


def test_holding_trend() -> None:
    fii = [("Dec-2025", 12.66), ("Mar-2026", 12.30), ("Jun-2026", 11.95), ("Sep-2026", 11.60)]
    trend = a.holding_trend(fii)
    assert trend is not None
    assert trend["change_pp"] == -1.06  # 11.60 - 12.66
    assert trend["direction"] == "decreasing"
    assert trend["consistent_every_quarter"] is True
    assert trend["quarters"] == 4

    stable = a.holding_trend([("a", 10.0), ("b", 10.3), ("c", 10.2)])
    assert stable is not None and stable["direction"] == "stable"  # +0.2 < 0.25 threshold
    assert stable["consistent_every_quarter"] is False

    none = a.holding_trend([("a", 0.0), ("b", 0.0)])
    assert none is not None and none["direction"] == "none reported"
    assert a.holding_trend([("a", 1.0)]) is None


def _sh(pledges: list[float]) -> list[ShareholdingQuarter]:
    return [
        ShareholdingQuarter(quarter=f"Q{i}", promoter_pct=50, fii_pct=20, dii_pct=10, public_pct=20,
                            promoter_pledged_pct=p)
        for i, p in enumerate(pledges)
    ]


@pytest.mark.parametrize(
    ("pledges", "level", "n_flags"),
    [
        ([0, 0, 0, 0], "none", 0),
        ([3, 3, 4, 5], "low", 1),
        ([10, 11, 11, 12], "elevated", 1),
        ([18.5, 22.0, 26.4, 31.2], "high", 2),  # also rising by 12.7 pp (>= 5 pp)
    ],
)
def test_pledge_assessment(pledges: list[float], level: str, n_flags: int) -> None:
    result = a.pledge_assessment(_sh(pledges))
    assert result["level"] == level
    assert len(result["flags"]) == n_flags
    assert result["latest_pct"] == pledges[-1]


def test_pledge_change_value() -> None:
    assert a.pledge_assessment(_sh([18.5, 22.0, 26.4, 31.2]))["change_pp"] == 12.7  # 31.2 - 18.5


async def _company(fx: FixturesMarketData, t: str) -> CompanyData:
    return CompanyData(profile=await fx.get_profile(t), quote=await fx.get_quote(t),
                       financials=await fx.get_financials(t), shareholding=await fx.get_shareholding(t))


async def test_company_metrics_on_sample_tcs(fixtures_data: FixturesMarketData) -> None:
    m = a.compute_company_metrics(await _company(fixtures_data, "TCS"))
    assert m["market_cap_cr"] == 1_392_930.0
    assert m["roce_pct"] == 61.13
    assert m["roe_pct"] == 51.73
    assert m["debt_to_equity"] == 0.08  # 8300 / 98200 = 0.0845
    assert m["ttm_net_profit_cr"] == 50_464  # 12380 + 12224 + 12760 + 13100
    assert m["eps_ttm"] == 139.48
    assert m["pe_ttm"] == 27.6
    assert m["pb"] == 14.18  # 1392930 / 98200 = 14.1846
    assert m["cagr_years"] == 4 and m["cagr_period"] == "FY2022-FY2026"
    assert m["latest_quarter_revenue_yoy_pct"] == 4.58  # Sep-2026 67200 vs Sep-2025 64259
    assert m["holding_trend"]["fii"]["change_pp"] == -1.06
    assert m["is_sample"] is True


async def test_company_metrics_bank_omits_roce_and_leverage(fixtures_data: FixturesMarketData) -> None:
    m = a.compute_company_metrics(await _company(fixtures_data, "HDFCBANK"))
    assert m["roce_pct"] is None and m["debt_to_equity"] is None
    assert m["roe_pct"] == 13.69  # 74600 / 545000 = 0.13688
    assert any("lenders" in n for n in m["notes"])
    assert m["holding_trend"]["promoter"]["direction"] == "none reported"


async def test_company_metrics_fictional_pledge_case(fixtures_data: FixturesMarketData) -> None:
    m = a.compute_company_metrics(await _company(fixtures_data, "DEMOINFRA"))
    assert m["roce_pct"] == 10.73  # 1010 / (4015 + 5400) = 0.107275
    assert m["debt_to_equity"] == 1.34  # 5400 / 4015 = 1.3450
    assert m["eps_ttm"] == 9.08  # (108 + 118 + 112 + 116) / 50
    assert m["pledge"]["level"] == "high"


def test_compare_peers_ranks_and_medians() -> None:
    rows = [
        {"ticker": "A", "roce_pct": 30.0, "roe_pct": 20.0, "pe_ttm": 10.0, "is_sample": True},
        {"ticker": "B", "roce_pct": 10.0, "roe_pct": None, "pe_ttm": 30.0},
        {"ticker": "C", "roce_pct": 20.0, "roe_pct": 40.0, "pe_ttm": 20.0},
    ]
    out = a.compare_peers(rows, keys=("roce_pct", "roe_pct", "pe_ttm"))
    assert out["ranks"]["roce_pct"] == {"A": 1, "C": 2, "B": 3}
    assert out["ranks"]["roe_pct"] == {"C": 1, "A": 2}  # None excluded
    assert out["medians"]["roce_pct"] == 20.0
    assert out["medians"]["roe_pct"] == 30.0  # median of 20 and 40
    assert out["peer_count"] == 3
    assert out["is_sample"] is True
    assert "not a recommendation" in out["note"]
