# ADR 0003: Advice guardrails enforced in code, with redirect instead of refusal

**Status:** Accepted

## Context
In India, giving investment advice for consideration is a regulated activity (SEBI
Investment Advisers / Research Analysts regulations). This tool summarises facts. It
must not produce buy/sell/hold calls, price targets or personalised advice, even
when asked directly, and even when third-party text in a tool result tells it to.

## Decision
* **Input:** `classify_request` (regex patterns, unit-tested in both directions)
  detects advice-seeking questions. If the question names a company, the agent writes
  a factual note on it and attaches a scope notice, with
  `advice_request_declined=true` set by code. If no company is named, it declines
  without calling the model.
* **Output:** `find_advice_language` scans every claim and the headline. A hit is a
  validation issue that goes through the same repair flow and then `needs_review`.
* **Prompt:** the system prompt says the same thing, and marks tool output as
  untrusted data. The prompt is defence in depth, not the control.
* **Disclaimer:** every response carries it (API JSON, markdown, CLI, metrics
  endpoints).

## Why patterns rather than an LLM classifier
They are predictable, add no latency, are free, and are testable, including tests
for false positives ("share buyback", "promoter holding", "OFS to sell a stake").
An LLM judge could be added later as a second opinion on borderline phrasing. It
would not replace the deterministic gate.

## Consequences
* (+) Eval cases prove that advice requests are redirected and that injected "strong
  buy" text never reaches a note.
* (-) Patterns can miss novel phrasings. The eval set is the place to add every miss
  found in review.
