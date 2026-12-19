# ADR 0001: A manual tool-use loop with a validate-and-repair step

**Status:** Accepted

## Context
Each research note must cite the tool result behind every figure, and that has to be
checked in code. To do that, the loop must (a) give each tool result a citation id
(`T1`, `T2` ...) as it is returned, (b) keep an id -> payload ledger, (c) after the
model's final answer, validate the note against that ledger and, when there are
problems, send precise feedback for one repair turn, and (d) enforce step and
tool-call budgets. We use `claude-opus-5-5` through the official `anthropic` SDK.

## Options
1. **SDK tool runner** (`client.beta.messages.tool_runner`). The SDK drives the loop
   and calls our functions.
2. **Managed Agents.** Anthropic hosts the loop and a sandbox.
3. **Manual loop** over `messages.create`.

## Decision
Option 3 (`app/agent.py`). The work this project cares about happens between turns:
tagging results, the ledger, validation and repair. Writing those as runner hooks
would hide the most important logic.

## Consequences
* (+) Citation ids, the ledger, guardrails and repair all live in one readable function.
* (+) The core path has no beta dependency (server-side refusal fallback is opt-in).
* (-) We own the protocol details:
  - append `response.content` unchanged (thinking blocks included);
  - return all parallel `tool_result`s in one user message;
  - mark failures with `is_error`;
  - never execute tool calls from a `max_tokens`-truncated turn;
  - handle `refusal` and `pause_turn`.

  Each is covered by a test in `tests/test_agent.py`.
* Managed Agents would fit better if notes needed a sandbox (e.g. the model running
  its own pandas over filings) or long-lived sessions. The tool runner would be
  enough if citation validation were dropped.
