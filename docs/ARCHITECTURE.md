# Architecture

## 1. Problem

A retail investor or analyst asks "give me the facts on TCS" or "research these ten
tickers". They want a short note they can trust. Every figure should be traceable to
its source, and the tool must not act as an unregistered adviser.

| Functional | Non-functional |
|---|---|
| Cited research note per company (JSON + markdown) | **Faithful**: every figure matches a cited tool output, enforced in code |
| Deterministic metrics + peer comparison | **In scope**: no recommendations, targets or personal advice, enforced in code |
| Batch jobs for N tickers with live progress | **Polite data access**: opt-in sources, rate limits, caching, no ToS workarounds |
| CLI, HTTP API, optional MCP server | **Testable offline**: no network or API key needed for tests or the eval gate |
| | **Observable**: Prometheus metrics, structured logs, per-note validation report |

## 2. Components (hexagonal)

```mermaid
flowchart TB
    subgraph Inbound
      CLI[CLI isra] --- API[FastAPI /v1] --- MCP[MCP server]
    end
    API --> JS[JobService + worker]
    CLI --> AG
    JS --> AG[ResearchAgent<br/>manual tool-use loop]
    AG -->|LLM port| LLM{{ClaudeLLM / DemoLLM / ScriptedLLM}}
    AG --> GR[Guardrails<br/>advice in/out]
    AG --> CV[Citation validator]
    AG --> TR[ToolRegistry<br/>validate, cache, label]
    MCP --> TR
    TR --> AN[Analytics<br/>pure functions]
    TR -->|TTL cache port| C[(Memory / Redis)]
    TR -->|MarketData port| D{{Fixtures SAMPLE / CSV export / NSE opt-in}}
    JS -->|queue, store, events ports| R[(Memory / Redis)]
```

`app/container.py` is the only place that picks adapters. Tests and evals swap in
`ScriptedLLM` / `DemoLLM` and reuse the rest of the wiring.

## 3. One research note

```mermaid
sequenceDiagram
    participant U as Caller
    participant A as ResearchAgent
    participant G as Guardrails
    participant L as Claude
    participant T as ToolRegistry
    participant V as Validator
    U->>A: question (+ticker)
    A->>G: classify_request
    G-->>A: advice? -> redirect flag / decline
    A->>L: request + tools (strict) + JSON schema
    L-->>A: tool_use x5 (parallel)
    A->>T: execute all (validated, cached)
    T-->>A: payloads -> tagged T1..T5, ledger
    A->>L: all tool_results in ONE user message
    L-->>A: end_turn: note JSON
    A->>V: validate figures vs cited payloads + advice language
    alt issues and repair budget left
      A->>L: validation_feedback
      L-->>A: corrected note
    end
    A-->>U: note + validation report + markdown + disclaimer
```

Stop reasons:

| Stop reason | Action |
|---|---|
| `tool_use` | run the tools |
| `end_turn` | validate the note |
| `refusal` | fail with the category (the server-side fallback has already been tried) |
| `max_tokens` with tool calls | return error results and execute nothing |
| `max_tokens` without tool calls | fail |
| `pause_turn` | continue |

## 4. Claude API usage

* `claude-opus-5-5` (configurable) is called through `client.beta.messages.create`
  with these settings:
  * `thinking={"type":"adaptive"}`
  * `output_config={"effort": ISRA_CLAUDE_EFFORT, "format": {"type":"json_schema", ...}}`
  * `strict: true` tool schemas
  * no `tool_choice` (forced tool choice returns a 400 on this model), and no
    sampling parameters or `budget_tokens`
* Refusal fallback: `betas=["server-side-fallback-2026-07-01"]`, `fallbacks="default"`.
* Prompt caching: the system prompt block has `cache_control`. The tool list is
  deterministic. Top-level auto-caching covers the growing conversation.
* The assistant `content` is appended back exactly as returned, so thinking blocks
  and their signatures are preserved.
* Tool output goes in `<tool_output id=... trust="untrusted">` with XML escaping. Text
  that looks like an injected instruction gets an extra `warning` attribute.
* Requests are non-streaming (`max_tokens` 16000), so `eager_input_streaming` is not
  used. Tool inputs are still validated against pydantic models before execution. If
  you switch to streaming, set it per tool and keep the validation.

## 5. Jobs, caching, streaming

* `POST /v1/jobs` normalises and de-duplicates the tickers, saves the job, publishes
  `job.queued`, and enqueues the job id.
* A worker (in-process for the memory backend, `python -m app.worker` for Redis)
  researches the tickers concurrently, `ISRA_JOB_CONCURRENCY` at a time. It saves
  each result as it finishes and publishes events:
  `job.running`, `ticker.started`, `tool.called`, `llm.response`, `validation`,
  `ticker.finished`, then `job.succeeded` or `job.failed`.
* `GET /v1/jobs/{id}/events` is SSE. It replays history and then streams live events.
  Clients resume with `Last-Event-ID`, and keep-alives are sent while idle.
* Tool results are cached by `(tool, canonical args)` with per-tool TTLs: quote 60s,
  statements and shareholding 24h, announcements 15m, metrics 1h. A second job over
  the same tickers makes no data calls (tested).

### Known trade-offs

* The Redis queue uses `BRPOP`, which is at-most-once: a worker crash loses that job.
  Research is idempotent and cheap to resubmit. The fix, if needed, is Redis Streams
  with consumer groups and `XAUTOCLAIM`, as in the sibling *agent-workflow-platform*
  repo.
* The in-memory backends are single-process only.
* Redis adapters are type-checked but not exercised against a live Redis in this
  repo's tests.

## 6. Security and compliance

* API key in `X-API-Key`. Keys come from env or a secret store, never from code.
* No broker integration, no order placement and no portfolio data. Nothing in the
  codebase can trade.
* Every response carries the disclaimer. Sample data is labelled at every layer:
  adapter, tool payload, note banner and README.
* Data access rules are in `docs/DATA_SOURCES.md`.

## 7. Scaling notes

The API and workers are stateless, and Redis holds jobs, events and the cache.
Workers mostly wait on the LLM, so scale them on queue depth rather than CPU.

Cost per note is roughly two LLM calls, plus at most one repair. The demo makes 2
calls; the real model's count varies. Prompt caching reuses the system prompt and
tool prefix across all notes.
