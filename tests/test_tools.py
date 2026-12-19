from __future__ import annotations

from app.cache import MemoryTTLCache
from app.data import FixturesMarketData
from app.domain import ResearchNote
from app.note import NOTE_SCHEMA
from app.tools import ToolRegistry, wrap_tool_output


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def registry(cache: MemoryTTLCache | None = None, ttls: dict[str, int] | None = None) -> ToolRegistry:
    return ToolRegistry(FixturesMarketData(), cache or MemoryTTLCache(), ttls or {"get_quote": 60})


def test_strict_definitions() -> None:
    defs = registry().api_definitions()
    by_name = {d["name"]: d for d in defs}
    assert by_name["get_quote"]["input_schema"] == {
        "type": "object",
        "properties": {"ticker": {"type": "string", "description": "NSE symbol, e.g. TCS, INFY, RELIANCE"}},
        "required": ["ticker"],
        "additionalProperties": False,
    }
    assert by_name["compare_peers"]["input_schema"]["properties"]["tickers"]["type"] == "array"
    assert all(d["strict"] is True for d in defs)
    assert defs == registry().api_definitions()  # deterministic -> cacheable prefix


def test_note_schema_matches_model() -> None:
    assert set(NOTE_SCHEMA["properties"]) == set(ResearchNote.model_fields)
    assert set(NOTE_SCHEMA["required"]) == set(ResearchNote.model_fields)
    assert NOTE_SCHEMA["additionalProperties"] is False


async def test_results_are_sample_labelled() -> None:
    outcome = await registry().execute("get_quote", {"ticker": "TCS"})
    assert not outcome.is_error
    assert outcome.payload["price"] == 3850.0
    assert "SAMPLE DATA" in outcome.payload["data_notice"]


async def test_cache_hit_and_ttl_expiry() -> None:
    clock = Clock()
    cache = MemoryTTLCache(clock=clock)
    reg = registry(cache, {"get_quote": 60})
    first = await reg.execute("get_quote", {"ticker": "tcs"})
    second = await reg.execute("get_quote", {"ticker": "TCS"})  # normalised -> same key
    assert not first.cached and second.cached and second.payload == first.payload
    clock.now = 61
    third = await reg.execute("get_quote", {"ticker": "TCS"})
    assert not third.cached
    assert cache.hits == 1


async def test_errors_are_not_cached() -> None:
    cache = MemoryTTLCache()
    reg = registry(cache, {"get_quote": 60})
    assert (await reg.execute("get_quote", {"ticker": "NOPE"})).is_error
    assert (await reg.execute("get_quote", {"ticker": "NOPE"})).cached is False


async def test_invalid_inputs() -> None:
    reg = registry()
    missing = await reg.execute("get_quote", {})
    assert missing.is_error and "invalid input" in missing.payload["error"]
    extra = await reg.execute("get_quote", {"ticker": "TCS", "x": 1})
    assert extra.is_error
    bad = await reg.execute("compare_peers", {"tickers": []})
    assert bad.is_error


async def test_compare_peers_adds_sector_peers() -> None:
    outcome = await registry().execute("compare_peers", {"tickers": ["INFY"]})
    assert not outcome.is_error
    assert outcome.payload["tickers"] == ["INFY", "TCS"]
    lonely = await registry().execute("compare_peers", {"tickers": ["ITC"]})
    assert lonely.is_error and "no same-sector peers" in lonely.payload["error"]
    explicit = await registry().execute("compare_peers", {"tickers": ["TCS", "ITC", "RELIANCE"]})
    assert explicit.payload["peer_count"] == 3


async def test_injection_detection_and_wrapping() -> None:
    outcome = await registry().execute("get_announcements", {"ticker": "DEMOINFRA"})
    assert outcome.suspicious
    wrapped = wrap_tool_output("T4", "get_announcements", {"h": "a < b & c"}, suspicious=True)
    assert wrapped.startswith('<tool_output id="T4" tool="get_announcements" trust="untrusted" warning=')
    assert "a &lt; b &amp; c" in wrapped
