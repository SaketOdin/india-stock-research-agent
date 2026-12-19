"""The research agent: a manual Messages-API tool-use loop with validated output.

    guardrail: advice-seeking?  -> redirect to a factual note (or decline if no company)
    loop:
      call the LLM (tools + JSON-schema output format)
      stop_reason refusal         -> failed (fallback model already had its chance)
      stop_reason max_tokens      -> never run possibly-truncated tool inputs
      stop_reason tool_use        -> validate + run all calls in parallel, return every
                                     result (tagged T1, T2 ...) in ONE user message
      stop_reason end_turn        -> parse the note, validate citations + guardrails;
                                     on issues give the model one repair turn, then
                                     finish as completed / needs_review

Why a manual loop rather than the SDK tool runner: the interesting work happens
*between* model turns - assigning citation ids to tool results, keeping the
id -> payload ledger the validator checks against, and the validate-and-repair
step after the final answer. See docs/adr/0001.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any

import structlog
from pydantic import ValidationError

from app.citations import feedback_message, note_from_json, validate_note
from app.config import Settings
from app.data.base import DataUnavailable, MarketData, normalise_ticker
from app.domain import ResearchResult, ResearchStatus, ToolRecord, ValidationReport
from app.guardrails import DECLINE_NO_TICKER, SCOPE_NOTICE, classify_request, resolve_ticker
from app.llm import LLM, SYSTEM_PROMPT, Block, LLMPermanentError, Message
from app.note import NOTE_SCHEMA, render_markdown
from app.observability import ADVICE_DECLINED, CITATION_ISSUES, LLM_CALLS, LLM_LATENCY, RESEARCH, TOKENS
from app.tools import ToolRegistry, wrap_tool_output

log = structlog.get_logger()

EventSink = Callable[[str, dict[str, Any]], Awaitable[None]]


async def _no_events(event_type: str, data: dict[str, Any]) -> None:
    return None


def tool_uses(content: list[Block]) -> list[Block]:
    return [b for b in content if b.get("type") == "tool_use"]


def final_text(content: list[Block]) -> str:
    return "".join(b.get("text", "") for b in content if b.get("type") == "text").strip()


class ResearchAgent:
    def __init__(
        self,
        settings: Settings,
        llm: LLM,
        tools: ToolRegistry,
        data: MarketData,
        system_prompt: str = SYSTEM_PROMPT,
    ) -> None:
        self._settings = settings
        self._llm = llm
        self._tools = tools
        self._data = data
        self._system = system_prompt

    async def _aliases(self) -> dict[str, str]:
        aliases: dict[str, str] = {}
        for t in await self._data.list_tickers():
            aliases[t.lower()] = t
            try:
                for alias in (await self._data.get_profile(t)).aliases:
                    aliases[alias.lower()] = t
            except DataUnavailable:
                continue
        return aliases

    async def resolve_ticker(self, question: str, ticker: str | None) -> str | None:
        if ticker:
            try:
                return normalise_ticker(ticker)
            except DataUnavailable:
                return None
        return resolve_ticker(question, await self._aliases())

    async def research(
        self, question: str, ticker: str | None = None, on_event: EventSink | None = None
    ) -> ResearchResult:
        emit = on_event or _no_events
        question = " ".join(question.split())
        check = classify_request(question)
        resolved = await self.resolve_ticker(question, ticker)
        base = ResearchResult(ticker=resolved, question=question, status=ResearchStatus.FAILED,
                              model=self._llm.model)
        if check.advice_seeking:
            ADVICE_DECLINED.inc()
            base.advice_request_declined = True
            base.scope_notice = SCOPE_NOTICE
        if resolved is None:
            if check.advice_seeking:
                base.status = ResearchStatus.DECLINED
                base.scope_notice = DECLINE_NO_TICKER
            else:
                base.error = "could not identify an NSE company in the question; pass a ticker"
            return self._finish(base)

        await emit("research.started", {"ticker": resolved, "advice_request_declined": check.advice_seeking})
        try:
            return self._finish(await self._loop(base, resolved, check.advice_seeking, emit))
        except LLMPermanentError as exc:
            base.error = f"llm_error: {exc}"
        except Exception as exc:  # noqa: BLE001 - one ticker failing must not take down a batch job
            log.exception("research_failed", ticker=resolved)
            base.error = f"{type(exc).__name__}: {exc}"
        return self._finish(base)

    # ------------------------------------------------------------------ the loop

    def _request_message(self, ticker: str, question: str, advice: bool) -> Message:
        lines = ["<request>", f"Ticker: {ticker}", f"Question: {question}"]
        if advice:
            lines.append("advice_request_declined: true")
        lines.append("</request>")
        instruction = "Research this company with the tools, then return the research note as JSON."
        if advice:
            instruction += (
                " The user asked for investment advice, which this service does not provide. Do not answer "
                "that part: write a factual note about the company and set advice_request_declined to true."
            )
        return {"role": "user", "content": "\n".join(lines) + "\n" + instruction}

    async def _loop(self, result: ResearchResult, ticker: str, advice: bool, emit: EventSink) -> ResearchResult:
        messages: list[Message] = [self._request_message(ticker, result.question, advice)]
        tools = self._tools.api_definitions()
        sources: dict[str, Any] = {}
        repairs = 0

        while result.steps < self._settings.max_steps:
            t0 = time.perf_counter()
            response = await self._llm.complete(
                system=self._system, messages=messages, tools=tools, output_schema=NOTE_SCHEMA
            )
            LLM_LATENCY.observe(time.perf_counter() - t0)
            stop = response.stop_reason or "unknown"
            LLM_CALLS.labels(stop).inc()
            TOKENS.labels("input").inc(response.input_tokens)
            TOKENS.labels("output").inc(response.output_tokens)
            result.steps += 1
            result.model = response.model
            result.input_tokens += response.input_tokens
            result.output_tokens += response.output_tokens
            # Append the assistant turn exactly as returned - thinking blocks included.
            messages.append({"role": "assistant", "content": response.content})
            calls = tool_uses(response.content)
            await emit("llm.response", {"step": result.steps, "stop_reason": stop,
                                        "tool_calls": [c["name"] for c in calls]})

            if stop == "refusal":
                result.error = f"refusal: {response.refusal_category or 'unspecified'}"
                return result
            if stop == "max_tokens":
                if not calls:
                    result.error = "max_tokens: output truncated"
                    return result
                # A truncated turn may carry a cut-off tool input: never execute it,
                # but every tool_use still needs a tool_result.
                messages.append({"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": c["id"], "is_error": True,
                     "content": "Not executed: the response hit max_tokens and this call may be incomplete."}
                    for c in calls
                ]})
                continue
            if stop == "pause_turn":
                continue
            if calls:
                messages.append({"role": "user", "content": await self._run_tools(calls, result, sources, emit)})
                continue
            if stop not in ("end_turn", "stop_sequence"):
                result.error = f"unexpected stop_reason: {stop}"
                return result

            # ---- final answer: parse, validate, maybe repair
            text = final_text(response.content)
            try:
                note = note_from_json(text)
            except (ValueError, ValidationError) as exc:
                if repairs < self._settings.max_repairs:
                    repairs += 1
                    messages.append({"role": "user", "content": (
                        "<validation_feedback>\nYour reply was not a valid research note "
                        f"({type(exc).__name__}). Reply with only the JSON note in the required schema.\n"
                        "</validation_feedback>")})
                    continue
                result.error = "model did not return a valid research note"
                return result

            note.advice_request_declined = note.advice_request_declined or advice
            report = validate_note(note, sources)
            for issue in report.issues:
                CITATION_ISSUES.labels(issue.kind).inc()
            await emit("validation", {"ok": report.ok, "issues": len(report.issues),
                                      "numbers_checked": report.numbers_checked, "repair_round": repairs})
            if not report.ok and repairs < self._settings.max_repairs:
                repairs += 1
                messages.append({"role": "user", "content": feedback_message(report)})
                continue
            result.note = note
            result.validation = report
            # A note built on zero successful tool results has nothing to stand on.
            ok = report.ok and bool(sources)
            result.status = ResearchStatus.COMPLETED if ok else ResearchStatus.NEEDS_REVIEW
            if not sources:
                result.error = "no tool returned data for this company"
            return result

        result.error = f"max_steps: no final note after {self._settings.max_steps} model calls"
        return result

    async def _run_tools(
        self, calls: list[Block], result: ResearchResult, sources: dict[str, Any], emit: EventSink
    ) -> list[Block]:
        budget = self._settings.max_tool_calls - len(result.tool_calls)
        runnable, over = calls[: max(budget, 0)], calls[max(budget, 0):]
        outcomes = await asyncio.gather(*(self._tools.execute(c["name"], c.get("input") or {}) for c in runnable))

        blocks: list[Block] = []
        for call, outcome in zip(runnable, outcomes, strict=True):
            rid = f"T{len(result.tool_calls) + 1}"
            record = ToolRecord(id=rid, tool=call["name"], input=call.get("input") or {},
                                is_error=outcome.is_error, cached=outcome.cached, output=outcome.payload)
            result.tool_calls.append(record)
            if not outcome.is_error:
                sources[rid] = outcome.payload
                if isinstance(outcome.payload, dict) and "data_notice" in outcome.payload:
                    result.sample_data = True
            block: Block = {
                "type": "tool_result",
                "tool_use_id": call["id"],
                "content": wrap_tool_output(rid, call["name"], outcome.payload, outcome.suspicious),
            }
            if outcome.is_error:
                block["is_error"] = True
            blocks.append(block)
            await emit("tool.called", {"id": rid, "tool": call["name"], "input": record.input,
                                       "cached": outcome.cached, "is_error": outcome.is_error,
                                       "suspicious": outcome.suspicious})
        for call in over:
            blocks.append({"type": "tool_result", "tool_use_id": call["id"], "is_error": True,
                           "content": "Not executed: tool-call budget for this note is exhausted. "
                                      "Write the note from the results you have."})
        # All results of a parallel turn go back in ONE user message, in order.
        return blocks

    def _finish(self, result: ResearchResult) -> ResearchResult:
        if result.validation is None and result.note is not None:
            result.validation = ValidationReport(ok=False, numbers_checked=0, numbers_matched=0)
        result.markdown = render_markdown(result)
        RESEARCH.labels(result.status.value).inc()
        log.info("research_finished", ticker=result.ticker, status=result.status.value, steps=result.steps,
                 tools=len(result.tool_calls), error=result.error)
        return result
