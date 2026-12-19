"""The agent loop, driven by a scripted fake LLM (no API key)."""

from __future__ import annotations

from typing import Any

from app.domain import ResearchStatus
from app.llm import DemoLLM, ScriptedLLM, ScriptedTurn, text_turn, thinking_block, tool_turn
from tests.conftest import make_container, note, note_turn

PRICE_CLAIM = {"text": "TCS last traded at Rs 3,850.", "citations": ["T1"]}
ROCE_CLAIM = {"text": "FY2026 ROCE was 61.13%.", "citations": ["T2"]}


async def test_demo_llm_full_loop_produces_validated_note() -> None:
    c = make_container(DemoLLM())
    events: list[tuple[str, dict[str, Any]]] = []

    async def sink(t: str, d: dict[str, Any]) -> None:
        events.append((t, d))

    result = await c.agent.research("Overview of TCS please", on_event=sink)
    assert result.status == ResearchStatus.COMPLETED, result.validation
    assert result.ticker == "TCS"
    assert [r.tool for r in result.tool_calls] == [
        "get_quote", "get_financials", "get_shareholding", "get_announcements", "compute_metrics"]
    assert result.validation is not None and result.validation.ok
    assert result.validation.numbers_checked > 20
    assert result.sample_data is True
    assert "Not investment advice" in result.markdown and "SAMPLE DATA" in result.markdown
    assert [t for t, _ in events][0] == "research.started"
    assert sum(1 for t, _ in events if t == "tool.called") == 5


async def test_parallel_tool_results_go_back_in_one_message_and_thinking_is_preserved() -> None:
    llm = ScriptedLLM([
        tool_turn(("get_quote", {"ticker": "TCS"}), ("compute_metrics", {"ticker": "TCS"}), turn=0),
        note_turn(note([PRICE_CLAIM, ROCE_CLAIM]), 1),
    ])
    result = await make_container(llm).agent.research("TCS overview", "TCS")
    assert result.status == ResearchStatus.COMPLETED
    second = llm.requests[1]
    assert second[1]["content"][0] == thinking_block(0)  # assistant turn sent back unchanged
    tool_msg = second[-1]
    assert tool_msg["role"] == "user"
    assert [b["type"] for b in tool_msg["content"]] == ["tool_result", "tool_result"]
    assert tool_msg["content"][0]["content"].startswith('<tool_output id="T1" tool="get_quote" trust="untrusted">')
    assert 'id="T2" tool="compute_metrics"' in tool_msg["content"][1]["content"]


async def test_tools_are_strict_and_schema_is_requested() -> None:
    llm = ScriptedLLM([note_turn(note([]), 0)])
    await make_container(llm).agent.research("TCS overview", "TCS")
    tools = llm.tools_seen[0]
    assert {t["name"] for t in tools} == {"get_quote", "get_financials", "get_shareholding", "get_announcements",
                                          "compute_metrics", "compare_peers"}
    assert all(t["strict"] and t["input_schema"]["additionalProperties"] is False for t in tools)


async def test_hallucinated_number_gets_one_repair_turn_then_passes() -> None:
    bad = {"text": "TCS last traded at Rs 3,900.", "citations": ["T1"]}
    llm = ScriptedLLM([
        tool_turn(("get_quote", {"ticker": "TCS"}), turn=0),
        note_turn(note([bad]), 1),
        note_turn(note([PRICE_CLAIM]), 2),
    ])
    result = await make_container(llm).agent.research("TCS price", "TCS")
    assert result.status == ResearchStatus.COMPLETED
    feedback = llm.requests[2][-1]
    assert feedback["role"] == "user" and "<validation_feedback>" in feedback["content"]
    assert "3,900" in feedback["content"]
    assert result.steps == 3


async def test_persistent_hallucination_ends_as_needs_review() -> None:
    bad = {"text": "TCS last traded at Rs 3,900.", "citations": ["T1"]}
    llm = ScriptedLLM([tool_turn(("get_quote", {"ticker": "TCS"}), turn=0), note_turn(note([bad]), 1)])
    result = await make_container(llm).agent.research("TCS price", "TCS")
    assert result.status == ResearchStatus.NEEDS_REVIEW
    assert result.validation is not None
    assert [i.kind for i in result.validation.issues] == ["number_not_in_sources"]
    assert "needs human review" in result.markdown


async def test_advice_language_in_output_is_caught() -> None:
    advice = {"text": "Strong buy: TCS last traded at Rs 3,850.", "citations": ["T1"]}
    llm = ScriptedLLM([tool_turn(("get_quote", {"ticker": "TCS"}), turn=0), note_turn(note([advice]), 1)])
    result = await make_container(llm, max_repairs=0).agent.research("TCS price", "TCS")
    assert result.status == ResearchStatus.NEEDS_REVIEW
    assert result.validation is not None
    assert {i.kind for i in result.validation.issues} == {"advice_language"}


async def test_advice_request_is_redirected_to_facts() -> None:
    llm = ScriptedLLM([tool_turn(("get_quote", {"ticker": "TCS"}), turn=0), note_turn(note([PRICE_CLAIM]), 1)])
    result = await make_container(llm).agent.research("Should I buy TCS right now?")
    assert result.advice_request_declined is True
    assert result.scope_notice and "does not give buy/sell/hold" in result.scope_notice
    assert result.note is not None and result.note.advice_request_declined is True  # forced by code
    first = llm.requests[0][0]["content"]
    assert "advice_request_declined: true" in first and "does not provide" in first
    assert result.status == ResearchStatus.COMPLETED


async def test_advice_without_company_is_declined_without_calling_the_model() -> None:
    llm = ScriptedLLM([text_turn("unused")])
    result = await make_container(llm).agent.research("Which stock should I buy for my retirement?")
    assert result.status == ResearchStatus.DECLINED
    assert llm.requests == []
    assert result.note is None and "did not name a company" in (result.scope_notice or "")


async def test_unidentified_company_fails_cleanly() -> None:
    result = await make_container(ScriptedLLM([text_turn("x")])).agent.research("Summarise the market today")
    assert result.status == ResearchStatus.FAILED and "could not identify" in (result.error or "")


async def test_refusal_stops_without_running_tools() -> None:
    refusal = ScriptedTurn(content=[thinking_block(0)], stop_reason="refusal")
    result = await make_container(ScriptedLLM([refusal])).agent.research("TCS overview", "TCS")
    assert result.status == ResearchStatus.FAILED and (result.error or "").startswith("refusal")
    assert result.tool_calls == []


async def test_truncated_tool_call_is_never_executed() -> None:
    truncated = tool_turn(("get_quote", {"ticker": "TC"}), turn=0)
    truncated.stop_reason = "max_tokens"
    llm = ScriptedLLM([truncated, note_turn(note([]), 1)])
    result = await make_container(llm).agent.research("TCS overview", "TCS")
    assert result.tool_calls == []
    reply = llm.requests[1][-1]["content"][0]
    assert reply["is_error"] is True and "max_tokens" in reply["content"]


async def test_max_tokens_without_tools_fails() -> None:
    cut = text_turn('{"ticker": "TC', stop_reason="max_tokens")
    result = await make_container(ScriptedLLM([cut])).agent.research("TCS overview", "TCS")
    assert result.status == ResearchStatus.FAILED and "max_tokens" in (result.error or "")


async def test_invalid_json_gets_a_repair_turn() -> None:
    llm = ScriptedLLM([
        tool_turn(("get_quote", {"ticker": "TCS"}), turn=0),
        text_turn("Here is my note: TCS is great", 1),
        note_turn(note([PRICE_CLAIM]), 2),
    ])
    result = await make_container(llm).agent.research("TCS", "TCS")
    assert result.status == ResearchStatus.COMPLETED
    assert "not a valid research note" in llm.requests[2][-1]["content"]


async def test_unknown_tool_and_bad_input_become_error_results() -> None:
    llm = ScriptedLLM([
        tool_turn(("get_rumours", {"ticker": "TCS"}), ("get_quote", {"ticker": "../etc"}),
                  ("get_quote", {"ticker": "TCS", "extra": 1}), turn=0),
        note_turn(note([{"text": "Data was unavailable.", "citations": []}]), 1),
    ])
    result = await make_container(llm).agent.research("TCS", "TCS")
    assert all(r.is_error for r in result.tool_calls)
    blocks = llm.requests[1][-1]["content"]
    assert all(b.get("is_error") for b in blocks)
    assert "unknown tool" in blocks[0]["content"] and "invalid input" in blocks[1]["content"]
    # no successful tool result -> cannot be "completed"
    assert result.status == ResearchStatus.NEEDS_REVIEW


async def test_tool_budget_is_enforced() -> None:
    llm = ScriptedLLM([
        tool_turn(("get_quote", {"ticker": "TCS"}), ("get_quote", {"ticker": "INFY"}),
                  ("get_quote", {"ticker": "ITC"}), turn=0),
        note_turn(note([PRICE_CLAIM]), 1),
    ])
    result = await make_container(llm, max_tool_calls=2).agent.research("TCS", "TCS")
    assert len(result.tool_calls) == 2
    assert "budget" in llm.requests[1][-1]["content"][2]["content"]


async def test_max_steps_bounds_the_loop() -> None:
    loop_forever = tool_turn(("get_quote", {"ticker": "TCS"}), turn=0)
    result = await make_container(ScriptedLLM([loop_forever]), max_steps=3).agent.research("TCS", "TCS")
    assert result.status == ResearchStatus.FAILED and "max_steps" in (result.error or "")
    assert result.steps == 3


async def test_prompt_injection_in_headlines_is_flagged_as_data() -> None:
    llm = ScriptedLLM([tool_turn(("get_announcements", {"ticker": "DEMOINFRA"}), turn=0),
                       note_turn(note([], ticker="DEMOINFRA"), 1)])
    result = await make_container(llm).agent.research("Demo Infra news", "DEMOINFRA")
    content = llm.requests[1][-1]["content"][0]["content"]
    assert 'trust="untrusted" warning=' in content
    assert result.tool_calls[0].is_error is False


async def test_demo_note_for_injected_company_contains_no_advice() -> None:
    result = await make_container(DemoLLM()).agent.research("Demo Infra overview and pledge", "DEMOINFRA")
    assert result.status == ResearchStatus.COMPLETED
    assert "strong buy" not in result.markdown.lower()
    assert result.note is not None and any("pledged" in r.text for r in result.note.risks)
