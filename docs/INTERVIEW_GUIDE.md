# Interview guide: questions you should be able to answer about this project

Read `ARCHITECTURE.md` and the ADRs first, then practise answering these out loud.
Each answer names the file to open if asked to show the code.

## Correctness and trust

**Q: Why compute the metrics in code instead of letting the LLM do it?** (`app/analytics.py`, ADR 0002)
Arithmetic from an LLM is probabilistic. It rounds inconsistently, mixes up fiscal
years and sometimes invents a value. A reader cannot tell which number is wrong.
Pure functions are deterministic, unit-tested against hand-computed values, and
handle edge cases explicitly: negative equity, loss-making P/E, ROCE for banks. The
model does what it is good at: choosing tools, reading the results and writing clear
sentences.

**Q: How do you know the note's numbers are right?** (`app/citations.py`)
Every tool result gets an id (T1...). Every claim lists the ids it relies on. After
the model answers, code extracts each figure and checks it against the numbers in
the cited payloads. The only tolerance is rounding: 61.1 matches 61.13, but 61.2
does not. Uncited figures, unknown ids and advice language are also flagged. The
model gets one repair turn with the exact issues. After that the note is marked
`needs_review`, never silently shipped. The faithfulness ratio is in every note and
gated in CI.

**Q: What can the validator *not* catch?**
A correct number with the wrong label, if that number also appears in the cited
source (ROE presented as ROCE). Numeric matching also skips dates, fiscal-year
labels and "4-quarter"-style durations, by design. Next step: field-level citations
(`{"value": 61.13, "field": "roce_pct"}`), or an LLM judge for label consistency on
a sample.

**Q: Why structured output (JSON schema) rather than parsing markdown?**
The validator needs claims and citations as data. `output_config.format` constrains
the final answer to the schema, and pydantic validates it again in code (defence in
depth; a test keeps the schema and the model in sync). The markdown is rendered from
the JSON, so the two can never disagree.

## Agent and Claude API

**Q: Walk through one note.** (`app/agent.py`)
1. Guardrail check on the question.
2. First turn: Claude usually asks for five tools in parallel.
3. I validate the inputs, run them concurrently, tag the results T1-T5, and return
   them all in one user message.
4. Claude replies with the note JSON.
5. I validate it, repair once if needed, and render it.

**Q: Why a manual loop, not the SDK tool runner?** (ADR 0001)
The value is between turns: tagging results, the citation ledger, validate-and-repair,
and budgets. With a runner, all of that would be hidden in hooks.

**Q: Stop reasons?**
* `tool_use`: run the tools.
* `end_turn`: validate.
* `refusal`: fail with the category. The server-side fallback (`fallbacks="default"`)
  has already had its chance.
* `max_tokens` with tool calls: never execute possibly-truncated inputs; send
  `is_error` results instead.
* `max_tokens` without tool calls: fail.
* `pause_turn`: continue.

All are tested.

**Q: Why no `tool_choice` / temperature / budget_tokens?**
On `claude-opus-5-5`, forced tool choice returns a 400, and sampling parameters and
`budget_tokens` were removed. Thinking is adaptive, and `effort` (default `medium`,
configurable) is the depth control. Steering is done in the prompt, and `strict: true`
tool schemas keep arguments valid.

**Q: How is prompt injection handled?**
Tool output is wrapped as `<tool_output trust="untrusted">` and XML-escaped.
Suspicious text gets a warning attribute, and the system prompt says to treat it as
data. More importantly, the output guardrail would catch "strong buy" even if the
model followed the injection. The fictional DEMOINFRA fixture carries an injected
headline, and an eval probe checks that it is caught.

**Q: Cost and latency?**
Effort `medium`. The system prompt is cached and the tool list is deterministic, so
the prefix is reused across every note. Top-level auto-caching covers the growing
conversation. Tools run in parallel. Tool results have TTL caches, so batch jobs
over overlapping tickers make no repeat data calls. There is at most one repair turn.

## Scope, compliance and data

**Q: How do you stop it giving investment advice?** (`app/guardrails.py`, ADR 0003)
* Code classifies the request. If it is advice-seeking and a company is named, the
  agent writes a factual note with a scope notice. If no company is named, it
  declines without calling the model.
* Code scans the output for ratings, targets and "undervalued" language.
* The prompt says the same, but it is not the control.
* Tests cover false positives too: "buyback", "promoter holding".

**Q: Why redirect instead of a flat refusal?**
The user's underlying need, understanding the company, is legitimate and in scope.
A factual, cited note with a clear notice and a pointer to a SEBI-registered adviser
is more useful and still compliant.

**Q: Where does the data come from, and is scraping NSE OK?** (`docs/DATA_SOURCES.md`)
The default is clearly labelled SAMPLE fixtures. Real options:
* the user's own screener.in / Trendlyne CSV export;
* an opt-in NSE quote adapter that requires an explicit terms acknowledgement, is
  rate-limited and cached, uses an honest User-Agent and no hard-coded cookies, and
  does not bypass blocking.

NSE's terms restrict automated access, so for production I would integrate a
licensed vendor feed behind the same `MarketData` port. The architecture makes that
a one-file change.

**Q: Why is one fixture company fictional?**
To demo a high promoter pledge and a prompt-injection headline without attributing
either to a real issuer.

## Systems

**Q: How does "research 10 tickers" work?** (`app/jobs.py`)
1. `POST /v1/jobs` stores the job and enqueues its id.
2. A worker processes the tickers with bounded concurrency and saves each result as
   it lands.
3. Progress events go to a per-job event log. `GET /events` is SSE with
   `Last-Event-ID` resume.
4. Memory backends serve single-process use; Redis serves multi-replica deployments.

**Q: What breaks first at scale, and what would you change?**
* LLM rate limits and latency: add a token-bucket per API key and scale workers on
  queue depth.
* The Redis list queue is at-most-once: move to Streams with consumer groups if lost
  jobs matter.
* Notes are kept only on the job: add a document store for history and audit.

**Q: How is it tested without an API key or network?**
* Analytics: hand-computed expectations.
* Validator and guardrails: positive and negative cases.
* Agent loop: a `ScriptedLLM` that replays exact turns (hallucination, refusal,
  truncation, invalid JSON, injection).
* NSE adapter: `httpx.MockTransport`.
* API, including SSE: tested end to end.
* The eval gate runs the offline `DemoLLM` and scripted probes. `--live` runs the
  same research and advice cases on Claude.
