# Data sources, licensing and polite access

**Default: bundled SAMPLE fixtures.** `app/data/sample/market_sample.json` holds
illustrative values for TCS, INFY, RELIANCE, HDFCBANK, ITC and one fictional company,
DEMOINFRA. The numbers are approximate or invented. Every object built from them has
`is_sample=True`, every tool payload carries a `data_notice`, and every rendered note
shows a SAMPLE DATA banner. Do not use them for decisions.

DEMOINFRA is fictional on purpose. It has a high, rising promoter pledge and a news
headline that contains a prompt injection, so both behaviours can be tested without
pinning them on a real issuer.

## Adapters

| Source | `ISRA_DATA_SOURCES` | Provides | Notes |
|---|---|---|---|
| Fixtures | `fixtures` | Everything | SAMPLE only. Used by tests, the eval gate and the demo |
| CSV export | `csv` | Quote, latest shareholding split, ratios the source reports | Your own screener.in / Trendlyne export (`ISRA_CSV_PATH` or `POST /v1/data/csv`). A screen export is a snapshot, so there are no multi-year statements or announcements |
| NSE public endpoints | `nse` | Quote only | Opt-in twice (see below). Best effort |

Sources are tried left to right (`csv,nse`). The tool never falls back to fixtures
on its own. Mixing sample values into a note built from real data would be worse than
reporting "data unavailable".

## NSE / BSE: read before enabling `nse`

- NSE's website terms restrict automated access. The JSON endpoints behind its quote
  pages are undocumented, can change without notice, and often block non-browser
  clients. Check the current terms of use and `robots.txt` yourself before you enable
  the adapter. This project cannot do that check for you.
- To enable it you must list `nse` **and** set `ISRA_NSE_ACKNOWLEDGE_TERMS=true`.
- The adapter sends an honest User-Agent. It sends no hard-coded cookies, tokens or
  keys, and it never tries to get around blocking. A 401 or 403 is reported as
  "data unavailable" and points you to the CSV route.
- It allows one request per `ISRA_NSE_MIN_INTERVAL_SECONDS` (default 3s), and the
  tool-result cache (quotes: 60s TTL) keeps repeated questions from fetching again.
- BSE: there is no adapter. The same rules would apply.
- For production, use a licensed market-data vendor, or the exchanges' official
  filings and data products. Add one as another `MarketData` adapter.

## CSV exports

Export a screen from an account you hold. Include an "NSE Code" / "Symbol" column.
Headers are matched through an alias table (`app/data/csv_upload.py`), and unknown
columns are ignored. `examples/screener_export_SAMPLE.csv` shows the format, using
fictional companies and illustrative values. Exported files stay local: `data/` is
git-ignored.
