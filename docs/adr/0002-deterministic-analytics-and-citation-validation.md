# ADR 0002: Metrics in code; every figure validated against cited tool output

**Status:** Accepted

## Context
In a financial summary, a wrong number is the worst failure. LLMs can do arithmetic
but they do not do it reliably. They round inconsistently, mix up periods and
sometimes invent figures. A reader cannot see which of these happened.

## Decision
1. All arithmetic (ROCE, ROE, CAGR, D/E, P/E, P/B, YoY, holding trends, pledge
   flags, peer ranks) is done in `app/analytics.py`. These are pure functions,
   unit-tested against hand-computed values. The model receives the results through
   the `compute_metrics` / `compare_peers` tools and is told not to calculate.
2. The final note is structured JSON (`output_config.format` with a JSON schema).
   Each claim lists the citation ids of the results it relies on.
3. `app/citations.py` extracts every figure from every claim and requires it to
   match a number in one of the claim's cited results. The tolerance only allows
   rounding: 61.1 matches 61.13, but 61.2 does not. Uncited figures, unknown ids and
   recommendation language are also flagged.
4. If there are issues, the model gets one repair turn with the exact problems. If
   problems remain, the note is returned as `needs_review` with the issues attached.
   It is never silently shipped.

## Consequences
* (+) Faithfulness is a measured metric (`numbers_matched / numbers_checked`) that is
  gated in CI and shown in every note.
* (+) Figures are checked mechanically, so a reviewer only has to check the wording.
* (-) Unit conversions ("2.69 lakh crore") are rejected by design. The prompt asks
  for figures exactly as returned.
* (-) Matching is numeric, not semantic. A correct number attached to the wrong
  label (ROE quoted as ROCE) passes as long as it appears in the cited source.
  Mitigation: claims cite narrow sources, and the eval checks key figures in context.
  A future step is a field-level check (`{"value": 61.13, "field": "roce_pct"}`).
