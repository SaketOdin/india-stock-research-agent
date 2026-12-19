"""Research-note JSON schema (for ``output_config.format``) and markdown rendering."""

from __future__ import annotations

import json
from typing import Any

from app.domain import Claim, ResearchResult, ResearchStatus

_CLAIM: dict[str, Any] = {
    "type": "object",
    "properties": {
        "text": {"type": "string", "description": "One factual sentence."},
        "citations": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Ids of the tool results (e.g. T3) that contain every figure in the sentence.",
        },
    },
    "required": ["text", "citations"],
    "additionalProperties": False,
}

# Hand-written rather than generated so the structured-output contract is explicit
# and stable (prompt-cache friendly); a test keeps it in sync with ``ResearchNote``.
NOTE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "ticker": {"type": "string"},
        "company": {"type": "string"},
        "headline": {"type": "string", "description": "Neutral one-line description; no opinions."},
        "advice_request_declined": {
            "type": "boolean",
            "description": "True if the user asked for a recommendation, target or personal advice.",
        },
        "summary": {"type": "array", "items": _CLAIM},
        "sections": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"title": {"type": "string"}, "claims": {"type": "array", "items": _CLAIM}},
                "required": ["title", "claims"],
                "additionalProperties": False,
            },
        },
        "risks": {"type": "array", "items": _CLAIM, "description": "Factual risk flags found in the data."},
    },
    "required": ["ticker", "company", "headline", "advice_request_declined", "summary", "sections", "risks"],
    "additionalProperties": False,
}


def _claim_md(claim: Claim) -> str:
    refs = " ".join(f"[{c}]" for c in claim.citations)
    return f"- {claim.text} {refs}".rstrip()


def render_markdown(result: ResearchResult) -> str:
    lines: list[str] = []
    note = result.note
    title = f"{note.company} ({note.ticker})" if note else (result.ticker or "Research request")
    lines.append(f"# Research note: {title}")
    lines.append("")
    lines.append(f"> **Not investment advice.** {result.disclaimer}")
    if result.sample_data:
        lines.append(">")
        lines.append("> **SAMPLE DATA:** figures come from the bundled illustrative fixtures, not real market data.")
    lines.append("")
    if result.scope_notice:
        lines.append(f"**Scope:** {result.scope_notice}")
        lines.append("")
    if note is None:
        lines.append(f"_Status: {result.status.value}_" + (f" - {result.error}" if result.error else ""))
        return "\n".join(lines) + "\n"

    lines.append(f"_{note.headline}_")
    lines.append("")
    lines.append("## Summary")
    lines.extend(_claim_md(c) for c in note.summary)
    for section in note.sections:
        lines.append("")
        lines.append(f"## {section.title}")
        lines.extend(_claim_md(c) for c in section.claims)
    if note.risks:
        lines.append("")
        lines.append("## Risk flags (factual)")
        lines.extend(_claim_md(c) for c in note.risks)

    lines.append("")
    lines.append("## Sources")
    lines.append("| Id | Tool | Input | Notes |")
    lines.append("|---|---|---|---|")
    for rec in result.tool_calls:
        notes = "error" if rec.is_error else ("cached" if rec.cached else "")
        lines.append(f"| {rec.id} | `{rec.tool}` | `{json.dumps(rec.input, sort_keys=True)}` | {notes} |")

    lines.append("")
    v = result.validation
    if v is not None:
        status = "passed" if v.ok else f"{len(v.issues)} issue(s) - needs human review"
        lines.append(
            f"**Citation check:** {status}; {v.numbers_matched}/{v.numbers_checked} figures matched "
            "their cited sources."
        )
        for issue in v.issues:
            lines.append(f"- `{issue.location}` {issue.kind}: {issue.detail}")
    if result.status == ResearchStatus.NEEDS_REVIEW:
        lines.append("")
        lines.append("_This note did not pass automated validation and should be reviewed before use._")
    return "\n".join(lines) + "\n"
