"""Deterministic financial analytics in plain Python.

The LLM never does arithmetic in this system: every ratio, growth rate and trend
is computed here, unit-tested against hand-computed values, and handed to the
model as a tool result it must cite. Functions return ``None`` when a metric is
undefined (zero/negative denominators, missing inputs, not meaningful for the
sector) rather than a misleading number.

Formulas (statement figures in INR crore, prices in INR):

* ROCE %            = EBIT / (total equity + total debt) * 100      (year-end capital employed)
* ROE %             = net profit / total equity * 100                (year-end equity)
* CAGR %            = ((end / start) ** (1 / years) - 1) * 100       (needs start, end > 0)
* Debt / equity     = total debt / total equity
* Market cap (cr)   = price * shares outstanding (crore)
* EPS (TTM, INR)    = sum of last 4 quarters' net profit (cr) / shares (cr)
* P/E (TTM)         = price / EPS (TTM)                              (needs EPS > 0)
* P/B               = market cap / latest total equity
* Earnings yield %  = 100 / P/E
* Holding change pp = last quarter % - first quarter %   (percentage points)
"""

from __future__ import annotations

import statistics
from typing import Any

from app.domain import CompanyData, QuarterlyResult, ShareholdingQuarter

FINANCIAL_SECTORS = {"banking", "bank", "nbfc", "financial services", "insurance"}
TREND_THRESHOLD_PP = 0.25  # changes smaller than this (in pp) are reported as "stable"
PLEDGE_ELEVATED_PCT = 10.0
PLEDGE_HIGH_PCT = 25.0
PLEDGE_RISE_FLAG_PP = 5.0


def _r(x: float | None, nd: int = 2) -> float | None:
    return None if x is None else round(x, nd)


def roce(ebit: float | None, equity: float, debt: float) -> float | None:
    capital_employed = equity + debt
    if ebit is None or capital_employed <= 0:
        return None
    return _r(ebit / capital_employed * 100)


def roe(net_profit: float, equity: float) -> float | None:
    if equity <= 0:
        return None
    return _r(net_profit / equity * 100)


def cagr(start: float, end: float, years: float) -> float | None:
    if years <= 0 or start <= 0 or end <= 0:
        return None
    return _r(((end / start) ** (1 / years) - 1) * 100)


def debt_to_equity(debt: float, equity: float) -> float | None:
    if equity <= 0:
        return None
    return _r(debt / equity)


def market_cap_cr(price: float, shares_cr: float | None) -> float | None:
    if shares_cr is None or shares_cr <= 0:
        return None
    return _r(price * shares_cr)


def ttm_sum(values: list[float]) -> float | None:
    """Trailing-twelve-month sum of the last four quarterly values."""
    if len(values) < 4:
        return None
    return _r(sum(values[-4:]))


def eps(net_profit_cr: float | None, shares_cr: float | None) -> float | None:
    if net_profit_cr is None or not shares_cr or shares_cr <= 0:
        return None
    return _r(net_profit_cr / shares_cr)


def pe_ratio(price: float, eps_value: float | None) -> float | None:
    if eps_value is None or eps_value <= 0:
        return None
    return _r(price / eps_value)


def price_to_book(mcap_cr: float | None, equity: float) -> float | None:
    if mcap_cr is None or equity <= 0:
        return None
    return _r(mcap_cr / equity)


def pct_change(old: float, new: float) -> float | None:
    if old == 0:
        return None
    return _r((new - old) / abs(old) * 100)


def yoy_latest_quarter(quarters: list[QuarterlyResult], field: str) -> float | None:
    """Latest quarter vs the same quarter a year earlier (needs 5 quarters)."""
    if len(quarters) < 5:
        return None
    return pct_change(getattr(quarters[-5], field), getattr(quarters[-1], field))


def holding_trend(
    series: list[tuple[str, float]], threshold_pp: float = TREND_THRESHOLD_PP
) -> dict[str, Any] | None:
    """Change in a holding over the given quarters (oldest first), in percentage points."""
    if len(series) < 2:
        return None
    (q0, v0), (q1, v1) = series[0], series[-1]
    change = round(v1 - v0, 2)
    if all(v == 0 for _, v in series):
        direction = "none reported"
    elif abs(change) < threshold_pp:
        direction = "stable"
    else:
        direction = "increasing" if change > 0 else "decreasing"
    diffs = [b - a for (_, a), (_, b) in zip(series, series[1:], strict=False)]
    consistent = all(d > 0 for d in diffs) or all(d < 0 for d in diffs)
    return {
        "start_quarter": q0,
        "end_quarter": q1,
        "start_pct": v0,
        "end_pct": v1,
        "change_pp": change,
        "direction": direction,
        "consistent_every_quarter": consistent,
        "quarters": len(series),
    }


def pledge_assessment(quarters: list[ShareholdingQuarter]) -> dict[str, Any]:
    if not quarters:
        return {"latest_pct": None, "change_pp": None, "level": "unknown", "flags": []}
    latest = quarters[-1].promoter_pledged_pct
    change = round(latest - quarters[0].promoter_pledged_pct, 2) if len(quarters) > 1 else 0.0
    if latest <= 0:
        level = "none"
    elif latest >= PLEDGE_HIGH_PCT:
        level = "high"
    elif latest >= PLEDGE_ELEVATED_PCT:
        level = "elevated"
    else:
        level = "low"
    flags: list[str] = []
    if latest > 0:
        flags.append(f"{latest}% of promoter holding is pledged ({level})")
    if change >= PLEDGE_RISE_FLAG_PP:
        flags.append(f"pledged share rose by {change} pp over {len(quarters)} quarters")
    return {"latest_pct": latest, "change_pp": change, "level": level, "flags": flags}


def compute_company_metrics(data: CompanyData) -> dict[str, Any]:
    profile, quote, fin, sh = data.profile, data.quote, data.financials, data.shareholding
    annual = fin.annual
    if not annual:
        raise ValueError("no annual financials")
    first, last = annual[0], annual[-1]
    years = len(annual) - 1
    is_financial = profile.sector.strip().lower() in FINANCIAL_SECTORS
    notes: list[str] = []

    mcap = market_cap_cr(quote.price, profile.shares_outstanding_cr)
    ttm_profit = ttm_sum([q.net_profit for q in fin.quarterly])
    eps_ttm = eps(ttm_profit, profile.shares_outstanding_cr)
    pe = pe_ratio(quote.price, eps_ttm)

    if is_financial:
        roce_value = None
        de_value = None
        notes.append("ROCE and debt/equity are not meaningful for lenders (borrowings are raw material); omitted.")
    else:
        roce_value = roce(last.ebit, last.total_equity, last.total_debt)
        de_value = debt_to_equity(last.total_debt, last.total_equity)
    if pe is None:
        notes.append("P/E not computed (needs four quarters of positive earnings and share count).")

    def series(attr: str) -> list[tuple[str, float]]:
        return [(q.quarter, float(getattr(q, attr))) for q in sh.quarters]

    trends = {
        "promoter": holding_trend(series("promoter_pct")),
        "fii": holding_trend(series("fii_pct")),
        "dii": holding_trend(series("dii_pct")),
    }
    if trends["promoter"] and trends["promoter"]["direction"] == "none reported":
        notes.append("No promoter group holding reported (professionally managed / widely held).")

    latest_q = fin.quarterly[-1] if fin.quarterly else None
    return {
        "ticker": profile.ticker,
        "company": profile.name,
        "sector": profile.sector,
        "currency_unit": fin.currency_unit,
        "price": quote.price,
        "price_as_of": quote.as_of,
        "market_cap_cr": mcap,
        "latest_fiscal_year": last.fiscal_year,
        "revenue_latest_cr": last.revenue,
        "net_profit_latest_cr": last.net_profit,
        "roce_pct": roce_value,
        "roe_pct": roe(last.net_profit, last.total_equity),
        "debt_to_equity": de_value,
        "cagr_period": f"{first.fiscal_year}-{last.fiscal_year}",
        "cagr_years": years,
        "revenue_cagr_pct": cagr(first.revenue, last.revenue, years),
        "profit_cagr_pct": cagr(first.net_profit, last.net_profit, years),
        "ttm_net_profit_cr": ttm_profit,
        "eps_ttm": eps_ttm,
        "pe_ttm": pe,
        "pb": price_to_book(mcap, last.total_equity),
        "earnings_yield_pct": _r(100 / pe) if pe else None,
        "latest_quarter": latest_q.quarter if latest_q else None,
        "latest_quarter_revenue_yoy_pct": yoy_latest_quarter(fin.quarterly, "revenue"),
        "latest_quarter_profit_yoy_pct": yoy_latest_quarter(fin.quarterly, "net_profit"),
        "holding_trend": trends,
        "pledge": pledge_assessment(sh.quarters),
        "notes": notes,
        "source": fin.source,
        "is_sample": fin.is_sample or quote.is_sample,
    }


PEER_METRICS = ("roce_pct", "roe_pct", "revenue_cagr_pct", "profit_cagr_pct", "debt_to_equity", "pe_ttm", "pb")


def compare_peers(metrics: list[dict[str, Any]], keys: tuple[str, ...] = PEER_METRICS) -> dict[str, Any]:
    """Side-by-side table, descriptive ranks (1 = highest value) and medians.

    Ranks describe ordering only; "higher" is not "better" for every metric (e.g.
    debt/equity, P/E) and the output says so - this is not a recommendation."""
    table = [{"ticker": m["ticker"], **{k: m.get(k) for k in keys}} for m in metrics]
    ranks: dict[str, dict[str, int]] = {}
    medians: dict[str, float | None] = {}
    for k in keys:
        present = [(row["ticker"], row[k]) for row in table if row[k] is not None]
        ordered = sorted(present, key=lambda tv: tv[1], reverse=True)
        ranks[k] = {t: i + 1 for i, (t, _) in enumerate(ordered)}
        medians[k] = _r(statistics.median(v for _, v in present)) if present else None
    return {
        "tickers": [m["ticker"] for m in metrics],
        "peer_count": len(metrics),
        "table": table,
        "ranks": ranks,
        "medians": medians,
        "note": "Ranks are descriptive (1 = highest value) and are not a recommendation.",
        "is_sample": any(m.get("is_sample") for m in metrics),
    }
