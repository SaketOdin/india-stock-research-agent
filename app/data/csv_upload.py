"""CSV adapter for a screener.in / Trendlyne export the user downloads themselves.

Exporting your own screen from a site you have an account on and loading the file
here keeps the tool on the right side of those sites' terms - it never scrapes them.
A screen export is a *snapshot* (one row per company, current values), so this
adapter can serve quotes, the latest shareholding split and source-reported ratios,
but not multi-year statements or announcements; those tools return a clear
``DataUnavailable`` error that the agent reports instead of guessing.

Column names differ between sites and change over time, so headers are matched
through an alias table after normalising (lower-case, alphanumerics only). Include
an "NSE Code" (screener.in) or "NSE Code"/"Symbol" (Trendlyne) column in the export.
"""

from __future__ import annotations

import csv
import io
import re
from datetime import date
from pathlib import Path

from app.data.base import DataUnavailable, normalise_ticker
from app.domain import (
    Announcements,
    CompanyProfile,
    Financials,
    Quote,
    Shareholding,
    ShareholdingQuarter,
)

ALIASES: dict[str, set[str]] = {
    "ticker": {"nsecode", "symbol", "ticker", "nsesymbol", "nsecodesymbol"},
    "name": {"name", "stock", "company", "companyname", "stockname"},
    "price": {"cmprs", "cmp", "currentprice", "price", "lastprice", "ltp", "currentpricers"},
    "market_cap_cr": {"marcaprscr", "marketcap", "marketcapitalization", "mcap", "marketcaprscr", "marcap"},
    "pe": {"pe", "pettmpricetoearnings", "pricetoearning", "peratio", "pettm"},
    "roce_pct": {"roce", "roceannual", "rocepct"},
    "roe_pct": {"roe", "roeannual", "roepct"},
    "debt_to_equity": {"debttoequity", "de", "debtequity"},
    "promoter_pct": {"promoterholding", "promoterholdinglatest", "promoterholdingpct", "promholding"},
    "fii_pct": {"fiiholding", "fiiholdingcurrentqtr", "fpiholding", "fiiholdingpct"},
    "dii_pct": {"diiholding", "diiholdingcurrentqtr", "diiholdingpct"},
    "pledge_pct": {"pledgedpercentage", "promoterholdingpledgepercentageqtr", "pledge", "pledgedpct"},
    "sector": {"sector", "industry", "sectorname"},
}

_NON_ALNUM = re.compile(r"[^a-z0-9]")


def _norm(header: str) -> str:
    return _NON_ALNUM.sub("", header.lower())


def _num(raw: str | None) -> float | None:
    if raw is None:
        return None
    cleaned = raw.replace(",", "").replace("%", "").replace("₹", "").strip()
    if cleaned in ("", "-", "NA", "N/A", "--"):
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


class ScreenerCsvMarketData:
    name = "csv"

    def __init__(self, text: str = "", as_of: str | None = None, label: str = "screener/trendlyne CSV") -> None:
        self._rows: dict[str, dict[str, str]] = {}
        self._as_of = as_of or date.today().isoformat()
        self._label = label
        if text:
            self.load_text(text)

    @classmethod
    def from_path(cls, path: str) -> ScreenerCsvMarketData:
        p = Path(path)
        as_of = date.fromtimestamp(p.stat().st_mtime).isoformat()
        return cls(p.read_text(encoding="utf-8-sig"), as_of=as_of, label=f"CSV export ({p.name})")

    def load_text(self, text: str) -> int:
        """Parse an export; returns the number of companies loaded."""
        reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
        if not reader.fieldnames:
            raise ValueError("CSV has no header row")
        mapping: dict[str, str] = {}
        for header in reader.fieldnames:
            key = _norm(header)
            for field, aliases in ALIASES.items():
                if key in aliases and field not in mapping:
                    mapping[field] = header
        if "ticker" not in mapping:
            raise ValueError("CSV needs a ticker column (e.g. 'NSE Code' or 'Symbol')")
        loaded = 0
        for row in reader:
            raw = (row.get(mapping["ticker"]) or "").strip()
            if not raw:
                continue
            try:
                ticker = normalise_ticker(raw)
            except DataUnavailable:
                continue
            self._rows[ticker] = {field: (row.get(col) or "").strip() for field, col in mapping.items()}
            loaded += 1
        return loaded

    def _row(self, ticker: str) -> dict[str, str]:
        t = normalise_ticker(ticker)
        if t not in self._rows:
            raise DataUnavailable(f"{t} is not in the loaded CSV export")
        return self._rows[t]

    @property
    def source(self) -> str:
        return f"{self._label} as of {self._as_of}"

    async def list_tickers(self) -> list[str]:
        return list(self._rows)

    async def get_profile(self, ticker: str) -> CompanyProfile:
        row = self._row(ticker)
        price, mcap = _num(row.get("price")), _num(row.get("market_cap_cr"))
        shares = round(mcap / price, 4) if price and mcap else None
        return CompanyProfile(
            ticker=normalise_ticker(ticker),
            name=row.get("name") or normalise_ticker(ticker),
            sector=row.get("sector") or "Unknown",
            shares_outstanding_cr=shares,
            source=self.source,
            is_sample=False,
        )

    async def get_quote(self, ticker: str) -> Quote:
        price = _num(self._row(ticker).get("price"))
        if price is None:
            raise DataUnavailable("CSV export has no price column for this row")
        return Quote(ticker=normalise_ticker(ticker), price=price, as_of=self._as_of, source=self.source,
                     is_sample=False)

    async def get_financials(self, ticker: str) -> Financials:
        self._row(ticker)
        raise DataUnavailable("a screen export has no multi-year statements; use get_reported_ratios data instead")

    async def get_shareholding(self, ticker: str) -> Shareholding:
        row = self._row(ticker)
        promoter, fii, dii = (_num(row.get(k)) for k in ("promoter_pct", "fii_pct", "dii_pct"))
        if promoter is None or fii is None or dii is None:
            raise DataUnavailable("CSV export lacks promoter/FII/DII holding columns")
        quarter = ShareholdingQuarter(
            quarter="latest (export)",
            promoter_pct=promoter,
            fii_pct=fii,
            dii_pct=dii,
            public_pct=round(100 - promoter - fii - dii, 2),
            promoter_pledged_pct=_num(row.get("pledge_pct")) or 0.0,
        )
        return Shareholding(ticker=normalise_ticker(ticker), quarters=[quarter], source=self.source, is_sample=False)

    async def get_announcements(self, ticker: str) -> Announcements:
        self._row(ticker)
        raise DataUnavailable("a screen export has no announcements; check the exchange filings page")

    async def get_reported_ratios(self, ticker: str) -> dict[str, float]:
        row = self._row(ticker)
        out = {
            k: v
            for k in ("pe", "roce_pct", "roe_pct", "debt_to_equity", "market_cap_cr")
            if (v := _num(row.get(k))) is not None
        }
        if not out:
            raise DataUnavailable("CSV export has no ratio columns for this row")
        return out
