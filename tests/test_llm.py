"""ClaudeLLM request shape, checked against a fake SDK client (no network, no key)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.llm import ClaudeLLM
from app.note import NOTE_SCHEMA


class FakeBlock:
    def __init__(self, data: dict[str, Any]) -> None:
        self._data = data

    def to_dict(self, mode: str = "python") -> dict[str, Any]:
        return self._data


class FakeMessages:
    def __init__(self, stop_reason: str = "end_turn", stop_details: Any = None) -> None:
        self.kwargs: dict[str, Any] = {}
        self._stop_reason = stop_reason
        self._stop_details = stop_details

    async def create(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        return SimpleNamespace(
            content=[FakeBlock({"type": "thinking", "thinking": "", "signature": "sig"}),
                     FakeBlock({"type": "text", "text": "{}"})],
            stop_reason=self._stop_reason,
            stop_details=self._stop_details,
            model="claude-opus-5-5",
            usage=SimpleNamespace(input_tokens=10, output_tokens=5, cache_read_input_tokens=100,
                                  cache_creation_input_tokens=0),
        )


def make_llm(monkeypatch: pytest.MonkeyPatch, fake: FakeMessages, fallback: bool = True) -> ClaudeLLM:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-not-a-real-key")
    llm = ClaudeLLM("claude-opus-5-5", "medium", 16000, server_fallback=fallback)
    llm._client = SimpleNamespace(beta=SimpleNamespace(messages=fake))  # type: ignore[assignment]
    return llm


async def test_request_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeMessages()
    llm = make_llm(monkeypatch, fake)
    tools = [{"name": "get_quote", "description": "d", "input_schema": {"type": "object"}, "strict": True}]
    resp = await llm.complete(system="SYS", messages=[{"role": "user", "content": "hi"}], tools=tools,
                              output_schema=NOTE_SCHEMA)
    k = fake.kwargs
    assert k["model"] == "claude-opus-5-5"
    assert k["thinking"] == {"type": "adaptive"}
    assert k["output_config"] == {"effort": "medium", "format": {"type": "json_schema", "schema": NOTE_SCHEMA}}
    assert k["system"] == [{"type": "text", "text": "SYS", "cache_control": {"type": "ephemeral"}}]
    assert k["cache_control"] == {"type": "ephemeral"}
    assert k["betas"] == ["server-side-fallback-2026-07-01"] and k["fallbacks"] == "default"
    for forbidden in ("temperature", "top_p", "top_k", "tool_choice", "budget_tokens"):
        assert forbidden not in k
    assert "budget_tokens" not in str(k["thinking"])
    # content round-trips exactly (thinking block + signature kept)
    assert resp.content[0] == {"type": "thinking", "thinking": "", "signature": "sig"}
    assert resp.input_tokens == 110 and resp.output_tokens == 5


async def test_fallback_can_be_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeMessages()
    await make_llm(monkeypatch, fake, fallback=False).complete(
        system="S", messages=[], tools=[], output_schema=NOTE_SCHEMA)
    assert "betas" not in fake.kwargs and "fallbacks" not in fake.kwargs


async def test_refusal_category_surfaces(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeMessages("refusal", SimpleNamespace(category="cyber"))
    resp = await make_llm(monkeypatch, fake).complete(system="S", messages=[], tools=[], output_schema=NOTE_SCHEMA)
    assert resp.stop_reason == "refusal" and resp.refusal_category == "cyber"
