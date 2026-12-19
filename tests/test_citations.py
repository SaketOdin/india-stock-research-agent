from __future__ import annotations

from typing import Any

import pytest

from app.citations import Figure, extract_figures, matches, source_numbers, validate_note
from app.domain import ResearchNote
from tests.conftest import note


def values(text: str) -> list[float]:
    return [f.value for f in extract_figures(text)]


def test_extracts_figures_and_ignores_labels() -> None:
    text = ("In FY2026 (Sep-2026 quarter) revenue was Rs 2,68,900 crore, up 4.58% over 4 quarters "
            "between Dec-2025 and Sep-2026 on 2026-12-18 in Q2 FY27 [T2]; P/E 27.6x.")
    assert values(text) == [268900.0, 4.58, 27.6]


def test_extract_handles_negative_and_ranges() -> None:
    assert values("change of -1.06 pp over FY2022-FY2026") == [-1.06]
    assert values("no numbers here") == []


@pytest.mark.parametrize(
    ("raw", "decimals", "source", "ok"),
    [
        (61.1, 1, 61.13, True),  # rounding allowed
        (61.0, 0, 61.13, True),
        (61.2, 1, 61.13, False),  # wrong after rounding
        (61.14, 2, 61.13, False),
        (1.06, 2, -1.06, True),  # magnitude match: "fell 1.06 pp"
        (3900.0, 0, 3850.0, False),
    ],
)
def test_matches_rounding_tolerance(raw: float, decimals: int, source: float, ok: bool) -> None:
    assert matches(Figure(raw=str(raw), value=raw, decimals=decimals), [source]) is ok


def test_source_numbers_walks_payload_and_strings() -> None:
    payload = {"a": 1, "b": [2.5, {"c": "dividend of Rs 11 per share"}], "flag": True, "none": None}
    assert sorted(source_numbers(payload)) == [1.0, 2.5, 11.0]


SOURCES: dict[str, Any] = {
    "T1": {"ticker": "TCS", "price": 3850.0, "as_of": "2026-12-18"},
    "T2": {"roce_pct": 61.13, "roe_pct": 51.73},
}


def _validate(raw: dict[str, Any]) -> Any:
    return validate_note(ResearchNote.model_validate(raw), SOURCES)


def test_clean_note_passes() -> None:
    report = _validate(note([
        {"text": "TCS last traded at Rs 3,850 as of 2026-12-18.", "citations": ["T1"]},
        {"text": "ROCE was 61.1% and ROE 51.73%.", "citations": ["T2"]},
        {"text": "Figures are sample data.", "citations": []},
    ]))
    assert report.ok and report.numbers_checked == 3 and report.numbers_matched == 3
    assert report.faithfulness == 1.0


def test_hallucinated_number_is_flagged() -> None:
    report = _validate(note([{"text": "TCS last traded at Rs 3,900.", "citations": ["T1"]}]))
    assert not report.ok
    assert [i.kind for i in report.issues] == ["number_not_in_sources"]
    assert report.issues[0].number == "3,900"
    assert report.faithfulness == 0.0


def test_uncited_number_is_flagged() -> None:
    report = _validate(note([{"text": "ROCE was 61.13%.", "citations": []}]))
    assert {i.kind for i in report.issues} == {"uncited_number"}


def test_unknown_citation_is_flagged() -> None:
    report = _validate(note([{"text": "ROCE was 61.13%.", "citations": ["T9"]}]))
    kinds = [i.kind for i in report.issues]
    assert "unknown_citation" in kinds


def test_wrong_citation_gets_hint_to_correct_source() -> None:
    report = _validate(note([{"text": "ROCE was 61.13%.", "citations": ["T1"]}]))
    assert report.issues[0].kind == "number_not_in_sources"
    assert "appears in T2" in report.issues[0].detail


def test_advice_language_is_flagged_anywhere() -> None:
    raw = note([{"text": "We recommend buying; the stock looks undervalued.", "citations": []}],
               risks=[{"text": "Target price of Rs 3,850.", "citations": ["T1"]}])
    report = _validate(raw)
    locations = {(i.kind, i.location) for i in report.issues}
    assert ("advice_language", "summary[0]") in locations
    assert ("advice_language", "risks[0]") in locations


def test_headline_numbers_must_exist_somewhere() -> None:
    report = _validate(note([], headline="TCS at Rs 9,999"))
    assert report.issues[0].location == "headline"
