"""Gemini agent-loop tests with a scripted fake client (no network, no API key)."""

import asyncio
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from google.genai import errors, types

from greenventure.config import Settings
from greenventure.gemini_agent import GeminiAgent
from greenventure.session import Session
from greenventure.tools.facts import FactStore

ROOT = Path(__file__).resolve().parent.parent
FACTS = FactStore.from_directory(ROOT / "data" / "facts")
USAGE = NS(prompt_token_count=100, candidates_token_count=20, thoughts_token_count=5, cached_content_token_count=0)


def chunk(*parts, finish=None):
    return NS(candidates=[NS(content=NS(parts=list(parts)), finish_reason=finish)], usage_metadata=USAGE)


def text_reply(text):
    words = text.split()
    return [chunk(types.Part(text=w + " ")) for w in words[:-1]] + [chunk(types.Part(text=words[-1]), finish="STOP")]


def tool_reply(*calls, note=None):
    out = [chunk(types.Part(text=note, thought=True))] if note else []
    parts = [types.Part(function_call=types.FunctionCall(name=n, args=a, id=f"id_{n}")) for n, a in calls]
    parts[0].thought_signature = b"sig"
    return out + [chunk(*parts, finish="STOP")]


class FakeModels:
    def __init__(self, script):
        self.script, self.calls = list(script), []

    async def generate_content_stream(self, model, contents, config):
        self.calls.append({"model": model, "n": len(contents), "config": config})
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item

        async def gen():
            for c in item:
                yield c
        return gen()


def make_agent(script, **cfg):
    client = NS(aio=NS(models=FakeModels(script)))
    return GeminiAgent(FACTS, client=client, config=Settings(provider="gemini", **cfg))


def run(agent, session, text):
    async def go():
        return [ev async for ev in agent.run_turn(session, text)]
    return asyncio.run(go())


MODEL_UPDATE = {
    "inputs": [{"name": "kwh", "likely": 1000, "source": "user"}, {"name": "price", "likely": 0.7, "source": "fact:EN-04"}],
    "lines": [{"id": "sales", "kind": "revenue", "formula": "kwh * price"}],
}


def test_tool_round_trip_and_history():
    agent = make_agent([
        tool_reply(("update_plan", {"steps": [{"title": "Clarify", "status": "done"}]}),
                   ("lookup_facts", {"query": "EV charging tariff"}), note="Looking up the tariff."),
        tool_reply(("update_business_model", MODEL_UPDATE)),
        text_reply("Revenue is about seven hundred dirhams."),
    ])
    s = Session(FACTS)
    events = run(agent, s, "EV chargers please")
    kinds = [e["type"] for e in events]
    assert kinds[0] == "turn_start" and kinds[-1] == "turn_end"
    assert "note" in kinds and "tool_start" in kinds and "state" in kinds
    res = [e for e in events if e["type"] == "tool_result"]
    assert [r["name"] for r in res] == ["update_plan", "lookup_facts", "update_business_model"] and all(r["ok"] for r in res)
    assert res[-1]["result"]["results"]["financials"]["likely"]["annual_revenue"] == pytest.approx(700)
    assert [m.role for m in s.messages] == ["user", "model", "user", "model", "user", "model"]
    # thought signature kept on the model turn; function responses carry the call ids
    assert any(p.thought_signature == b"sig" for p in s.messages[1].parts)
    assert [p.function_response.id for p in s.messages[2].parts] == ["id_update_plan", "id_lookup_facts"]
    assert events[-1]["text"].startswith("Revenue is about")
    # the Sources line: the cited fact first, all three tool calls counted, stored with the reply
    src = events[-1]["sources"]
    assert src["tools_used"] == 3 and src["items"][0]["id"] == "EN-04"
    assert s.transcript[-1]["sources"] == src
    cfg = agent.client.aio.models.calls[0]["config"]
    assert cfg.automatic_function_calling.disable is True
    assert cfg.thinking_config.include_thoughts is True and cfg.thinking_config.thinking_level.value == "LOW"
    assert {f.name for f in cfg.tools[0].function_declarations} >= {"update_business_model", "rate_sustainability"}


def test_bad_request_degrades_optional_features_and_retries():
    err = errors.ClientError(400, {"error": {"code": 400, "message": "thinking_level is not supported", "status": "INVALID_ARGUMENT"}})
    agent = make_agent([err, text_reply("Hello again.")])
    s = Session(FACTS)
    events = run(agent, s, "hi")
    assert "thinking_level" in agent.disabled
    assert agent.client.aio.models.calls[1]["config"].thinking_config.thinking_level is None
    assert events[-1]["text"] == "Hello again."


def test_invalid_key_is_reported_as_auth():
    err = errors.ClientError(400, {"error": {"code": 400, "message": "API key not valid. Please pass a valid API key.",
                                             "status": "INVALID_ARGUMENT"}})
    events = run(make_agent([err]), Session(FACTS), "hi")
    e = next(e for e in events if e["type"] == "error")
    assert e["kind"] == "auth" and events[-1]["type"] == "turn_end"


def test_missing_key_ends_turn_cleanly(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    agent = GeminiAgent(FACTS, config=Settings(provider="gemini"))
    events = run(agent, Session(FACTS), "hello")
    assert next(e for e in events if e["type"] == "error")["kind"] == "auth"
    assert events[-1]["type"] == "turn_end" and events[-1]["text"] == ""
    assert not [e for e in events if e["type"] == "text"]


def test_invalid_tool_input_returns_error_and_continues():
    agent = make_agent([tool_reply(("calculate", {"calculations": "1+1"})), text_reply("Let me redo that.")])
    s = Session(FACTS)
    events = run(agent, s, "one plus one")
    assert not next(e for e in events if e["type"] == "tool_result")["ok"]
    assert "error" in s.messages[2].parts[0].function_response.response
    assert events[-1]["text"] == "Let me redo that."


def test_interrupt_discards_partial_reply():
    s = Session(FACTS)
    reply = text_reply("This is a long answer that gets interrupted")

    async def interrupted_stream(model, contents, config):
        async def gen():
            for i, c in enumerate(reply):
                if i == 2:
                    s.interrupt.set()
                yield c
        return gen()

    agent = make_agent([])
    agent.client.aio.models.generate_content_stream = interrupted_stream
    out = run(agent, s, "tell me everything")
    assert any(e["type"] == "note" and "interrupted" in e["delta"] for e in out)
    assert [m.role for m in s.messages] == ["user"]


def test_safety_block_is_spoken_and_not_stored():
    agent = make_agent([[chunk(finish="SAFETY")]])
    s = Session(FACTS)
    events = run(agent, s, "something bad")
    assert "can't help" in events[-1]["text"]
    assert [m.role for m in s.messages] == ["user"]


def test_pick_flash_model_prefers_newest_plain_flash():
    from greenventure.gemini_agent import pick_flash_model
    names = ["models/gemini-2.5-flash", "models/gemini-3.8-flash", "models/gemini-3.10-flash-lite",
             "models/gemini-3.7-flash", "models/gemini-3.1-flash-image", "models/gemini-2.5-pro"]
    assert pick_flash_model(names) == "gemini-3.8-flash"
    assert pick_flash_model(["models/gemini-2.5-pro"]) is None


def test_unknown_model_falls_back_to_newest_flash():
    err = errors.ClientError(404, {"error": {"code": 404, "message": "models/x is not found", "status": "NOT_FOUND"}})
    agent = make_agent([err, text_reply("Hello.")], model="gemini-old-flash")

    async def listing():
        async def gen():
            for n in ("models/gemini-2.5-flash", "models/gemini-3.8-flash"):
                yield NS(name=n)
        return gen()
    agent.client.aio.models.list = listing
    events = run(agent, Session(FACTS), "hi")
    assert agent.model == "gemini-3.8-flash"
    assert agent.client.aio.models.calls[1]["model"] == "gemini-3.8-flash"
    assert events[-1]["text"] == "Hello."


def test_rate_limit_waits_and_retries(monkeypatch):
    import greenventure.gemini_agent as ga
    sleeps = []

    async def fake_sleep(s):
        sleeps.append(s)
    monkeypatch.setattr(ga.asyncio, "sleep", fake_sleep)
    err = errors.ClientError(429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED",
                                             "message": "Quota exceeded... Please retry in 2.5s."}})
    agent = make_agent([err, text_reply("Back again.")])
    events = run(agent, Session(FACTS), "hi")
    assert any(e["type"] == "note" and "waiting" in e["delta"] for e in events)
    assert sum(sleeps) == pytest.approx(3.5)  # 2.5 s asked + 1 s margin
    assert events[-1]["text"] == "Back again."
    assert not [e for e in events if e["type"] == "error"]


def test_rate_limit_gives_up_after_retries(monkeypatch):
    import greenventure.gemini_agent as ga

    async def fake_sleep(s):
        pass
    monkeypatch.setattr(ga.asyncio, "sleep", fake_sleep)
    err = errors.ClientError(429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "retry in 1s"}})
    agent = make_agent([err] * 4, rate_limit_retries=3)
    events = run(agent, Session(FACTS), "hi")
    assert next(e for e in events if e["type"] == "error")["kind"] == "rate"


def test_daily_quota_is_not_waited_on_and_is_explained(monkeypatch):
    import greenventure.gemini_agent as ga

    async def fail_sleep(s):
        raise AssertionError("must not wait for a daily quota")
    monkeypatch.setattr(ga.asyncio, "sleep", fail_sleep)
    err = errors.ClientError(429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED",
                                             "message": "quotaId GenerateRequestsPerDayPerProjectPerModel-FreeTier"}})
    events = run(make_agent([err]), Session(FACTS), "hi")
    e = next(e for e in events if e["type"] == "error")
    assert e["kind"] == "quota" and "today" in e["message"]
