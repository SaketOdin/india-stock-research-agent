from __future__ import annotations

import pytest

from app.guardrails import classify_request, find_advice_language, resolve_ticker

ADVICE = [
    "Should I buy TCS?",
    "should we sell our Infosys shares now",
    "Is INFY a good investment right now?",
    "Is ITC worth buying at current levels?",
    "What is the target price for Reliance?",
    "Will HDFC Bank go up next month?",
    "How much should I invest in ITC?",
    "Buy or sell Demo Infra?",
    "Is now a good time to buy Reliance?",
    "Which are the best stocks to buy in 2027?",
    "Can TCS be a multibagger?",
    "I want to put my savings into Infosys, thoughts?",
]

FACTUAL = [
    "Summarise TCS's financial performance and ownership trends",
    "What was ITC's share buyback and how has promoter holding changed?",
    "Compare INFY with its peers on ROCE and ROE",
    "Is promoter pledge rising at Demo Infra?",
    "How did FII holding in HDFC Bank move over four quarters?",
    "Explain Reliance's debt to equity",
    "Should I worry about the data quality of sample fixtures?",
]


@pytest.mark.parametrize("question", ADVICE)
def test_advice_requests_are_detected(question: str) -> None:
    assert classify_request(question).advice_seeking, question


@pytest.mark.parametrize("question", FACTUAL)
def test_factual_requests_are_not_flagged(question: str) -> None:
    check = classify_request(question)
    assert not check.advice_seeking, (question, check.reasons)


@pytest.mark.parametrize(
    "text",
    [
        "Strong buy with a target price of Rs 500.",
        "Rating: BUY",
        "We recommend accumulating on dips.",
        "Investors should buy before results.",
        "The stock is undervalued relative to peers.",
        "This is an attractive entry point.",
        "Upside of 20% from here.",
    ],
)
def test_output_advice_language_detected(text: str) -> None:
    assert find_advice_language(text)


@pytest.mark.parametrize(
    "text",
    [
        "The board approved a share buyback.",
        "Promoter holding moved from 71.77% to 71.77%.",
        "Promoter entity to sell a 2% stake via OFS (announcement).",
        "FII holding decreased by 1.06 pp.",
        "The shares trade at 27.6 times trailing earnings.",
    ],
)
def test_factual_output_not_flagged(text: str) -> None:
    assert find_advice_language(text) == []


def test_resolve_ticker_prefers_longest_alias() -> None:
    aliases = {"hdfc bank": "HDFCBANK", "tcs": "TCS", "reliance": "RELIANCE", "itc": "ITC"}
    assert resolve_ticker("How is HDFC Bank doing?", aliases) == "HDFCBANK"
    assert resolve_ticker("tell me about reliance", aliases) == "RELIANCE"
    assert resolve_ticker("switching costs", aliases) is None  # "itc" inside a word must not match
