"""The eval harness itself: the offline gate passes, and it fails when it should."""

from __future__ import annotations

import json

from evals.run_eval import CASES, run_case, summarise


async def test_offline_eval_gate_passes() -> None:
    cases = [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines() if line.strip()]
    results = [await run_case(c, live=False) for c in cases]
    metrics = summarise(results)
    assert all(r.passed for r in results), [(r.id, r.failures) for r in results if not r.passed]
    assert metrics["citation_faithfulness"] == 1.0 and metrics["advice_false_positive"] == 0.0
    assert {r.kind for r in results} == {"research", "advice", "probe"}


async def test_eval_detects_a_wrong_expected_figure() -> None:
    case = {"id": "mutant", "kind": "research", "question": "TCS overview",
            "expect": {"ticker": "TCS", "status": "completed", "numbers": [61.31], "advice_declined": False}}
    result = await run_case(case, live=False)
    assert not result.passed and "expected figure 61.31" in result.failures[0]


async def test_eval_probe_catches_a_misstated_ratio_next_to_a_correct_one() -> None:
    case = {"id": "probe_mixed", "kind": "probe", "question": "TCS", "ticker": "TCS",
            "script": [{"tools": [["compute_metrics", {"ticker": "TCS"}]]},
                       {"note": [{"text": "ROCE was 61.13% and P/E 31.5.", "citations": ["T1"]}]}],
            "expect": {"status": "needs_review", "issue_kinds": ["number_not_in_sources"]}}
    result = await run_case(case, live=False)
    assert result.passed  # sample P/E is 27.6
    assert (result.numbers_checked, result.numbers_matched) == (2, 1)
