"""Citation validation: every number in a note must come from a tool result it cites.

Each tool result the model sees is tagged with an id (``T1``, ``T2`` ...). Every
claim in the structured note lists the ids it relies on. This module checks, in
code, that

1. every claim containing a number cites at least one result (``uncited_number``);
2. every cited id exists and was a successful result (``unknown_citation``);
3. every number in the claim matches a number in one of the cited results
   (``number_not_in_sources``) - allowing only for rounding: a claim of "61.1%"
   matches a source value of 61.13 because 61.13 rounds to 61.1; "61.2%" does not;
4. no claim contains recommendation language (``advice_language``, see
   ``app.guardrails``).

Signs are compared by magnitude (a claim may say "fell 1.06 pp" for a change of
-1.06). Dates, fiscal-year/quarter labels, "4-quarter"-style durations and the
citation markers themselves are not treated as figures. Unit conversions (crore to
lakh crore) are deliberately *not* supported: the prompt tells the model to quote
figures as the tools return them, and anything else is flagged for a human.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from app.domain import Claim, ResearchNote, ValidationIssue, ValidationReport
from app.guardrails import find_advice_language

_MONTHS = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*"
IGNORED_SPANS = re.compile(
    "|".join(
        [
            r"\b\d{4}-\d{2}-\d{2}\b",  # ISO dates
            r"\bFY\s?'?\d{2,4}(?:\s?[-\u2013\u2014/]\s?(?:FY)?\s?'?\d{2,4})?",  # FY2026, FY22-26
            rf"\b{_MONTHS}[\s\-']?\d{{2,4}}\b",  # Sep-2026, Dec 25
            r"\bQ[1-4](?:\s?FY\s?'?\d{2,4})?\b",  # Q2, Q2 FY27
            r"\b\d+\s?-?\s?(?:quarters?|years?|yrs?|months?|weeks?|days?)\b",  # 4-quarter, 5 years
            r"\[?\bT\d+\b\]?",  # citation markers
            r"\b(?:19|20)\d{2}\b(?![.,]\d)",  # bare years
        ]
    ),
    re.IGNORECASE,
)
NUMBER = re.compile(r"(?<![A-Za-z0-9.])-?\d[\d,]*(?:\.\d+)?")


@dataclass(frozen=True)
class Figure:
    raw: str
    value: float
    decimals: int


def extract_figures(text: str) -> list[Figure]:
    cleaned = IGNORED_SPANS.sub(" ", text)
    out: list[Figure] = []
    for m in NUMBER.finditer(cleaned):
        raw = m.group(0).rstrip(",")
        digits = raw.replace(",", "")
        try:
            value = float(digits)
        except ValueError:
            continue
        decimals = len(digits.split(".", 1)[1]) if "." in digits else 0
        out.append(Figure(raw=raw, value=value, decimals=decimals))
    return out


def source_numbers(payload: Any) -> list[float]:
    """All numeric leaves of a tool payload, plus figures quoted inside its strings
    (headlines, flags)."""
    if isinstance(payload, bool) or payload is None:
        return []
    if isinstance(payload, int | float):
        return [float(payload)]
    if isinstance(payload, str):
        return [f.value for f in extract_figures(payload)]
    if isinstance(payload, dict):
        return [n for v in payload.values() for n in source_numbers(v)]
    if isinstance(payload, list):
        return [n for v in payload for n in source_numbers(v)]
    return []


def matches(figure: Figure, candidates: list[float]) -> bool:
    tolerance = 0.5 * 10 ** (-figure.decimals) + 1e-9
    target = abs(figure.value)
    return any(abs(target - abs(c)) <= tolerance for c in candidates)


def _claims(note: ResearchNote) -> Iterator[tuple[str, Claim]]:
    for i, c in enumerate(note.summary):
        yield f"summary[{i}]", c
    for si, section in enumerate(note.sections):
        for ci, c in enumerate(section.claims):
            yield f"sections[{si}].claims[{ci}]", c
    for i, c in enumerate(note.risks):
        yield f"risks[{i}]", c


def validate_note(note: ResearchNote, sources: dict[str, Any]) -> ValidationReport:
    """``sources`` maps citation id -> payload of each *successful* tool result."""
    numbers = {rid: source_numbers(payload) for rid, payload in sources.items()}
    all_numbers = [n for ns in numbers.values() for n in ns]
    issues: list[ValidationIssue] = []
    checked = matched = 0

    # The headline carries no citation list; its figures must exist in some result.
    for fig in extract_figures(note.headline):
        checked += 1
        if matches(fig, all_numbers):
            matched += 1
        else:
            issues.append(ValidationIssue(kind="number_not_in_sources", location="headline", number=fig.raw,
                                          detail=f"{fig.raw} does not appear in any tool result"))
    for hit in find_advice_language(note.headline):
        issues.append(ValidationIssue(kind="advice_language", location="headline", detail=hit))

    for loc, claim in _claims(note):
        figures = extract_figures(claim.text)
        unknown = [c for c in claim.citations if c not in sources]
        for c in unknown:
            issues.append(ValidationIssue(kind="unknown_citation", location=loc,
                                          detail=f"{c} is not a successful tool result in this research run"))
        cited = [n for c in claim.citations if c in numbers for n in numbers[c]]
        if figures and not claim.citations:
            issues.append(ValidationIssue(kind="uncited_number", location=loc,
                                          number=", ".join(f.raw for f in figures),
                                          detail="claim contains figures but cites no tool result"))
        for fig in figures:
            checked += 1
            if matches(fig, cited):
                matched += 1
                continue
            if claim.citations:
                found_in = [rid for rid, ns in numbers.items() if matches(fig, ns)]
                hint = f"; it appears in {', '.join(found_in)} - cite that result" if found_in else ""
                issues.append(ValidationIssue(kind="number_not_in_sources", location=loc, number=fig.raw,
                                              detail=f"{fig.raw} not found in cited results "
                                                     f"{', '.join(claim.citations)}{hint}"))
        for hit in find_advice_language(claim.text):
            issues.append(ValidationIssue(kind="advice_language", location=loc, detail=hit))

    return ValidationReport(ok=not issues, numbers_checked=checked, numbers_matched=matched, issues=issues)


def feedback_message(report: ValidationReport) -> str:
    lines = [f"- {i.location}: {i.kind} - {i.detail}" for i in report.issues[:25]]
    return (
        "<validation_feedback>\nAutomated checks rejected the note:\n"
        + "\n".join(lines)
        + "\nRewrite the complete note as JSON. Every figure must be copied (or rounded) from a cited tool "
        "result; cite the result ids that contain it; remove any claim you cannot support; never include "
        "recommendations, ratings or price targets.\n</validation_feedback>"
    )


def note_from_json(text: str) -> ResearchNote:
    return ResearchNote.model_validate(json.loads(text))
