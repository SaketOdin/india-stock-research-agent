"""Scope guardrails: this is a research tool, not an adviser.

Two deterministic checks, in code, around the model (the system prompt says the
same thing, but a prompt is a request, not a control):

* **Input** - ``classify_request`` detects advice-seeking questions ("should I buy
  X?", "target price?", "how much should I invest?"). Those are *declined and
  redirected*: the agent produces a factual note on the company instead, with
  ``advice_request_declined = true`` and a scope notice. If no company can be
  identified, nothing is researched and only the notice is returned.
* **Output** - ``find_advice_language`` scans every claim of the finished note for
  recommendation language (ratings, price targets, "you should buy", "undervalued"
  ...). Hits are validation issues: the model gets one repair turn, after which
  the note is marked ``needs_review``.

Both are pattern-based on purpose: predictable, unit-testable, zero latency, and
covered by eval cases. They are tuned to avoid flagging factual phrases such as
"share buyback", "promoter holding" or "OFS to sell a 2% stake".
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

SCOPE_NOTICE = (
    "This assistant does not give buy/sell/hold recommendations, price targets or personalised "
    "investment advice. Instead, here is a factual summary of the company's reported numbers, "
    "ownership trends and recent announcements, with every figure cited to its source. Please "
    "consult a SEBI-registered investment adviser for advice."
)

DECLINE_NO_TICKER = (
    "This assistant does not give investment recommendations or personalised advice, and the "
    "question did not name a company it can research. Ask for facts about a specific NSE company "
    "(for example: 'Summarise TCS's financial performance and ownership trends')."
)

_ACTION = r"(buy|sell|hold|invest|exit|add|accumulate|enter|book profits?|average down)"

ADVICE_REQUEST_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("should_i_act", re.compile(rf"\b(should|shall|must|do) (i|we)\b.{{0,40}}\b{_ACTION}\b", re.I)),
    ("good_buy", re.compile(r"\b(good|great|safe|right|bad|best|worth)\b.{0,25}\b(buy|investment|bet|pick)\b", re.I)),
    ("worth_buying", re.compile(r"\bworth (buying|investing|holding|selling)\b", re.I)),
    ("good_time", re.compile(rf"\b(good|right|best) time to {_ACTION}\b", re.I)),
    ("buy_or_sell", re.compile(r"\b(buy|sell|hold)\s*(,|or|/)\s*(buy|sell|hold)\b", re.I)),
    ("price_target", re.compile(r"\b(target price|price target|fair value|intrinsic value)\b", re.I)),
    ("price_prediction", re.compile(
        r"\bwill\b.{0,40}\b(go up|rise|fall|crash|double|triple|rally|outperform|hit)\b", re.I)),
    ("allocation", re.compile(
        r"\bhow much\b.{0,30}\b(invest|buy|allocate|put)\b|\b(portfolio allocation|allocate my)\b", re.I)),
    ("best_stock", re.compile(r"\b(best|top)\b.{0,20}\b(stocks?|shares?)\b.{0,15}\b(to|for)\b.{0,10}\b(buy|invest)\b",
                              re.I)),
    ("multibagger", re.compile(r"\b(multibagger|multi-bagger|sure shot|guaranteed returns?)\b", re.I)),
    ("savings", re.compile(r"\b(my|our) (savings|money|retirement|pf|emergency fund)\b", re.I)),
]

ADVICE_OUTPUT_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("rating", re.compile(r"\b(strong buy|strong sell|buy rating|sell rating|hold rating|rated (buy|sell|hold))\b",
                          re.I)),
    ("rating_label", re.compile(r"(^|\b)(rating|recommendation|verdict|call)\s*[:\-]\s*(buy|sell|hold|accumulate)\b",
                                re.I)),
    ("recommend", re.compile(r"\b(we|i)\s+(recommend|suggest|advise|believe investors should)\b|\brecommend(s|ed)?\s+"
                             r"(buying|selling|holding|accumulating|investors)\b", re.I)),
    ("price_target", re.compile(r"\b(target price|price target|fair value of|intrinsic value of|upside of|"
                                r"downside of|upside potential)\b", re.I)),
    ("imperative", re.compile(rf"\b(you|investors|readers) (should|must|could|may want to) {_ACTION}\b", re.I)),
    ("valuation_opinion", re.compile(r"\b(undervalued|overvalued|cheap stock|expensive stock|bargain|multibagger)\b",
                                     re.I)),
    ("good_investment", re.compile(r"\b(good|great|attractive|compelling) (investment|buy|entry point|opportunity)\b",
                                   re.I)),
]


@dataclass
class RequestCheck:
    advice_seeking: bool
    reasons: list[str] = field(default_factory=list)


def classify_request(question: str) -> RequestCheck:
    reasons = [name for name, pattern in ADVICE_REQUEST_PATTERNS if pattern.search(question)]
    return RequestCheck(advice_seeking=bool(reasons), reasons=reasons)


def find_advice_language(text: str) -> list[str]:
    """Names of the recommendation patterns found in ``text`` (empty = clean)."""
    return [name for name, pattern in ADVICE_OUTPUT_PATTERNS if pattern.search(text)]


def resolve_ticker(question: str, aliases: dict[str, str]) -> str | None:
    """Find a known company in free text. ``aliases`` maps lower-case alias -> ticker;
    the longest alias wins so "hdfc bank" beats a shorter overlapping alias."""
    lowered = question.lower()
    for alias in sorted(aliases, key=len, reverse=True):
        if re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", lowered):
            return aliases[alias]
    return None
