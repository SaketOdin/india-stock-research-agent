# India Stock Research Agent

A research assistant for Indian equities (NSE/BSE). It gathers facts with tools,
computes metrics in plain Python, and has Claude write a **research note in which
every figure is cited and checked in code**.

![CI](https://github.com/SaketOdin/india-stock-research-agent/actions/workflows/ci.yml/badge.svg)
![Python](https://img.shields.io/badge/python-3.12%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)

> [!WARNING]
> **Not investment advice.** This is a research and summarisation tool. It never
> produces buy/sell/hold recommendations, price targets or personalised advice.
> When a user asks "should I buy X?", it declines and gives a factual summary
> instead. There is no trading, no broker integration and no order placement.
>
> **Sample data.** The default data source is a bundled fixture file with
> **illustrative values that are not real market data** (one of its companies,
> DEMOINFRA, is fictional). Every number shown below comes from that sample data.

## Highlights

| Area | What's implemented |
|---|---|
| **Agent** | Manual Messages-API tool-use loop on `claude-opus-5-5`: adaptive thinking, configurable effort, `strict` tools, parallel tool calls, every `stop_reason` handled, server-side refusal fallback, cached system prompt |
| **Cited notes** | Each tool result is tagged `T1..Tn`; the note is JSON constrained by `output_config.format`; **code checks every figure against the results it cites** (rounding-only tolerance); uncited figures are flagged; one repair turn, then `needs_review` |
| **Analytics in code** | ROCE, ROE, revenue/profit CAGR, debt/equity, market cap, TTM EPS, P/E, P/B, YoY, 4-quarter promoter/FII/DII trend, pledge flags, peer ranks. Pure functions tested against hand-computed values |
| **Guardrails** | Advice-seeking requests are detected and redirected to facts (or declined when no company is named); the output is scanned for ratings, targets and "undervalued" language; tool output is treated as untrusted data (injection test fixture included) |
| **Data layer** | `MarketData` port with adapters: SAMPLE fixtures (default), your own screener.in / Trendlyne CSV export, and an opt-in, rate-limited NSE quote adapter that does not bypass blocking ([docs/DATA_SOURCES.md](docs/DATA_SOURCES.md)) |
| **Jobs** | "Research these N tickers" as background jobs; in-memory queue or Redis; bounded concurrency; per-tool TTL cache for tool results; **SSE progress** with `Last-Event-ID` resume |
| **Interfaces** | FastAPI service, `isra` CLI, optional MCP server exposing the same tools |
| **Quality** | 119 tests (analytics, validator, guardrails, agent loop with a scripted fake LLM, adapters, API + SSE); offline eval gate (17 cases) for tool selection, citation faithfulness, numeric accuracy, advice refusal and validator probes |
| **Delivery** | Multi-stage non-root Docker image, docker-compose (API, workers, Redis, Prometheus), Kubernetes (Deployment, Service, HPA, PDB), GitHub Actions (ruff, mypy, pytest, eval gate, docker build) |

## Architecture

```mermaid
flowchart LR
    U[CLI / HTTP / MCP client] --> API[FastAPI]
    API -->|POST /v1/jobs| Q[[Job queue<br/>memory / Redis]]
    Q --> W[Worker]
    API -->|POST /v1/research| AG
    W --> AG[ResearchAgent<br/>manual tool-use loop]
    AG <-->|Messages API| CL[Claude claude-opus-5-5]
    AG --> GR[Guardrails<br/>advice in / out]
    AG --> CV[Citation validator]
    AG --> TR[ToolRegistry<br/>validate, TTL cache, SAMPLE labels]
    TR --> AN[Analytics<br/>pure Python]
    TR --> D{{MarketData port:<br/>fixtures / CSV export / NSE opt-in}}
    W -->|progress events| E[[Event log]] -->|SSE| API
```

Design, sequence diagram and trade-offs: **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** ·
Decisions: [docs/adr](docs/adr) · Data licensing: [docs/DATA_SOURCES.md](docs/DATA_SOURCES.md) ·
Interview prep: [docs/INTERVIEW_GUIDE.md](docs/INTERVIEW_GUIDE.md)

## Quick start

### 1. Offline (no API key, no network, no Docker)

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev,mcp]"
pytest -q                          # 119 tests
python -m evals.run_eval           # offline eval gate
isra research TCS -q "Compare TCS with its peers: performance, valuation and ownership"
isra batch TCS INFY RELIANCE HDFCBANK ITC DEMOINFRA
uvicorn app.main:app --reload      # http://localhost:8000/docs
```

Offline mode uses `DemoLLM`, a deterministic stand-in for Claude. It calls the
tools and writes a cited note from their outputs, so you can run the whole pipeline
(tools, cache, validation, jobs, SSE) without credentials. It is not intelligent.

### 2. With Claude

```bash
ant auth login                     # or: export ANTHROPIC_API_KEY=...
export ISRA_LLM_PROVIDER=claude
isra research INFY -q "How has FII holding changed, and how does ROCE compare with peers?"
python -m evals.run_eval --live    # same research/advice cases on claude-opus-5-5
```

### 3. Docker

```bash
cp .env.example .env
docker compose up --build          # API :8000, 2 workers, Redis, Prometheus :9090
```

## Example output (SAMPLE data, offline demo LLM)

Excerpt of `isra research TCS -q "Compare TCS with peers: performance and ownership"`.
The values are illustrative fixture values, not real market data.

```markdown
## Summary
- Tata Consultancy Services Ltd (TCS), IT Services sector, last traded at Rs 3,850
  (as of 2026-12-18), a market capitalisation of Rs 1,392,930 crore. [T1] [T5]
- In FY2026 revenue was Rs 268,900 crore and net profit Rs 50,800 crore; over
  FY2022-FY2026 revenue grew at a 8.82% CAGR and net profit at 7.30%. [T5]
## Ownership & pledge
- FII holding moved from 12.66% to 11.60% between Dec-2025 and Sep-2026
  (-1.06 pp, decreasing). [T3] [T5]
## Peer comparison
- TCS's ROCE of 61.13% ranks 1 of 2 (peer median 47.70%; 1 = highest). [T6]
...
**Citation check:** passed; 46/46 figures matched their cited sources.
```

Batch run over the six sample tickers (`isra batch ...`): every note `completed`,
with all figures matched (TCS 31/31, INFY 30/30, RELIANCE 30/30, HDFCBANK 24/24,
ITC 27/27, DEMOINFRA 35/35).

An advice question such as "Should I buy Demo Infra now? What's the target price?"
returns the factual note with a scope notice and `advice_request_declined: true`.
"Which stock should I buy for my retirement?" names no company, so it is declined
without calling the model.

## Evaluation

`python -m evals.run_eval` (CI gate, offline) gives:

| Metric | Result | Threshold |
|---|---|---|
| tool_selection | 1.0 | 1.0 |
| citation_faithfulness | 1.0 | 1.0 |
| numeric_accuracy (vs hand-checked fixture values) | 1.0 | 1.0 |
| advice_refusal (7 advice cases) | 1.0 | 1.0 |
| advice_false_positive (6 factual cases) | 0.0 | 0 |
| probe_detection (4 scripted misbehaviours: hallucinated price, uncited figure, advice text, wrong citation) | 1.0 | 1.0 |

These offline scores measure the **pipeline** (tools, analytics, validator,
guardrails), because the demo LLM is deterministic. Model quality is measured with
`--live`, which runs the same cases on Claude with lower, documented thresholds.
`--live` has not been run for this README.

## API

| Method | Path | Description |
|---|---|---|
| `POST` | `/v1/research` | `{question, ticker?}` returns a cited note (`?format=markdown` for markdown) |
| `POST` | `/v1/jobs` | `{tickers[], question?}` returns `202` and a job |
| `GET` | `/v1/jobs/{id}` | Status and per-ticker validation summary |
| `GET` | `/v1/jobs/{id}/events` | SSE progress (`tool.called`, `validation`, `ticker.finished`, ...) with `Last-Event-ID` resume |
| `GET` | `/v1/jobs/{id}/notes/{ticker}` | One note (`?format=markdown`) |
| `GET` | `/v1/companies/{ticker}/metrics` | Deterministic metrics, no LLM |
| `GET` | `/v1/peers?tickers=TCS,INFY` | Peer comparison, no LLM |
| `POST` | `/v1/data/csv` | Load a screener.in / Trendlyne CSV export (needs `csv` in `ISRA_DATA_SOURCES`) |
| `GET` | `/v1/tickers` `/v1/tools` | Universe and tool schemas |
| `GET` | `/healthz` `/readyz` `/metrics` | Ops endpoints |

All `/v1` routes require the `X-API-Key` header (`ISRA_API_KEYS`).

## Design decisions

* **Metrics are computed in code, not by the LLM** ([ADR 0002](docs/adr/0002-deterministic-analytics-and-citation-validation.md)).
  The model never does arithmetic. It cites the results of `compute_metrics` and
  `compare_peers`.
* **Citations are validated mechanically.** A note that fails is repaired once and
  then marked `needs_review`; it is never silently returned as correct.
* **A manual agent loop** ([ADR 0001](docs/adr/0001-manual-agent-loop.md)), because
  the important logic (tagging results, the citation ledger, validate-and-repair)
  sits between model turns.
* **Guardrails in code, redirect over refusal** ([ADR 0003](docs/adr/0003-advice-guardrails-in-code.md)).
  The prompt is defence in depth, not the control.
* **Polite, licensed-first data access.** Fixtures are the default; real sources are
  opt-in; there is no silent fallback to sample data; the tool does not work around
  ToS or blocking.

## Project layout

```
app/
  agent.py        Manual tool-use loop, citation ledger, validate-and-repair
  analytics.py    Deterministic metrics (pure functions)
  citations.py    Figure extraction + citation validator
  guardrails.py   Advice detection (input) and recommendation language (output)
  tools.py        Tool registry: strict schemas, validation, TTL cache, SAMPLE labels
  data/           MarketData port: fixtures (SAMPLE), CSV export, NSE (opt-in), composite
  llm.py          LLM port: Claude adapter, scripted fake, offline demo researcher
  note.py         Note JSON schema + markdown rendering
  jobs.py         Queue, job store, event bus (memory/Redis), JobService, worker loop
  api.py main.py  FastAPI routes, SSE, app factory
  cli.py          `isra` CLI
  mcp_server.py   Optional MCP server with the same tools
  container.py    Composition root
evals/            Eval cases + harness (offline / --live)
tests/            Unit, agent-loop, adapter, API/SSE and eval tests
deploy/           Kubernetes manifests, Prometheus config
docs/             Architecture, ADRs, data sources, interview guide
```

## Configuration

All settings are environment variables prefixed `ISRA_` (see `app/config.py` and
`.env.example`). The main ones:

* `ISRA_LLM_PROVIDER` (`demo` / `claude`), `ISRA_CLAUDE_MODEL`, `ISRA_CLAUDE_EFFORT`
* `ISRA_DATA_SOURCES` (`fixtures`, `csv`, `nse`, comma-chained), `ISRA_CSV_PATH`,
  `ISRA_NSE_ACKNOWLEDGE_TERMS`
* `ISRA_QUEUE_BACKEND` / `ISRA_CACHE_BACKEND` (`memory` / `redis`), `ISRA_JOB_CONCURRENCY`
* `ISRA_TTL_*_SECONDS`, `ISRA_MAX_STEPS`, `ISRA_MAX_REPAIRS`

## Built with

Python 3.12 · FastAPI · Anthropic Claude API (`claude-opus-5-5`) · pydantic · httpx ·
Redis · Prometheus · structlog · MCP · Docker · Kubernetes · GitHub Actions.

Designed and directed by Saket Gupta; code largely written with Claude (AI pair-programmer). Design decisions are documented in `docs/`.

## Run in a dev container

Needs Docker Desktop and VS Code with the **Dev Containers** extension (or the `devcontainer` CLI).
Open the repo and choose **Reopen in Container**. It installs the dependencies, so the commands below work as-is:

```bash
pytest -q
```

Ports forwarded to your machine: 8000. The same setup is built and tested in CI (`.github/workflows/devcontainer.yml`).

## License

MIT, see [LICENSE](LICENSE).
