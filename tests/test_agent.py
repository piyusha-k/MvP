"""Agent-loop tests with a scripted fake Claude client (no network, no API key).

They check the parts of the loop that matter in a live demo: tool round-trips, a
valid append-only history, graceful degradation when the API rejects an optional
feature, interrupts, malformed tool input, and the server's SSE stream.
"""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace as NS

import anthropic
import httpx2
import pytest

from greenventure.agent import GreenVentureAgent
from greenventure.config import Settings
from greenventure.session import Session
from greenventure.tools.facts import FactStore

ROOT = Path(__file__).resolve().parent.parent
FACTS = FactStore.from_directory(ROOT / "data" / "facts")
USAGE = NS(input_tokens=100, output_tokens=20, cache_read_input_tokens=50)


# ----------------------------------------------------------------- fake client
def text_reply(text):
    events = [NS(type="content_block_start", index=0, content_block=NS(type="text"))]
    events += [NS(type="content_block_delta", index=0, delta=NS(type="text_delta", text=w + " ")) for w in text.split()]
    return NS(content=[NS(type="text", text=text)], stop_reason="end_turn", usage=USAGE), events


def tool_reply(*calls, note=None):
    content, events = [], []
    if note:
        content.append(NS(type="thinking", thinking=note))
        events.append(NS(type="content_block_start", index=0, content_block=NS(type="thinking")))
        events.append(NS(type="content_block_delta", index=0, delta=NS(type="thinking_delta", thinking=note)))
        events.append(NS(type="content_block_stop", index=0))
    for i, (name, args) in enumerate(calls, start=len(content)):
        block = NS(type="tool_use", id=f"toolu_{name}_{i}", name=name, input=args)
        content.append(block)
        events.append(NS(type="content_block_start", index=i, content_block=block))
    return NS(content=content, stop_reason="tool_use", usage=USAGE), events


class FakeStream:
    def __init__(self, message, events, on_event=None):
        self.message, self.events, self.on_event = message, events, on_event

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def __aiter__(self):
        return self._gen()

    async def _gen(self):
        for e in self.events:
            if self.on_event:
                self.on_event(e)
            yield e

    async def get_final_message(self):
        return self.message


class FakeMessages:
    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def stream(self, **params):
        self.calls.append({k: v for k, v in params.items() if k != "messages"} | {"n_messages": len(params["messages"])})
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return FakeStream(*item)


class FakeClient:
    def __init__(self, script):
        self.messages = FakeMessages(script)
        self.beta = NS(messages=self.messages)


def make_agent(script, **cfg):
    return GreenVentureAgent(FACTS, client=FakeClient(script), config=Settings(**cfg))


def run(agent, session, text):
    async def go():
        return [ev async for ev in agent.run_turn(session, text)]
    return asyncio.run(go())


def bad_request(message):
    req = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    return anthropic.BadRequestError(message, response=httpx2.Response(400, request=req), body=None)


MODEL_UPDATE = {
    "profile": {"idea": "EV charging at a mall car park", "location": "Dubai"},
    "inputs": [
        {"name": "kwh_year", "likely": 438000, "source": "calc", "note": "20 bays x 3 x 365 x 20 kWh"},
        {"name": "sell", "likely": 0.70, "source": "fact:EN-04"},
        {"name": "buy", "likely": 0.44, "source": "fact:EN-01,EN-02"},
        {"name": "capex_total", "likely": 600000, "source": "user"},
    ],
    "lines": [
        {"id": "capex", "kind": "capex", "formula": "capex_total"},
        {"id": "sales", "kind": "revenue", "formula": "kwh_year * sell"},
        {"id": "power", "kind": "opex", "formula": "kwh_year * buy"},
    ],
}


# ----------------------------------------------------------------------- tests
def test_full_turn_with_tools_builds_valid_history():
    agent = make_agent([
        tool_reply(("update_plan", {"steps": [{"title": "Clarify", "status": "done"},
                                              {"title": "Model the money", "status": "in_progress"}]}),
                   ("lookup_facts", {"query": "electricity tariff"}), note="Checking the tariff."),
        tool_reply(("update_business_model", MODEL_UPDATE)),
        text_reply("Assuming twenty bays, profit is most likely about one hundred and fourteen thousand dirhams."),
    ])
    s = Session(FACTS)
    events = run(agent, s, "I want to put EV chargers in a mall car park")
    types = [e["type"] for e in events]
    assert types[0] == "turn_start" and types[-1] == "turn_end"
    assert "note" in types and "tool_start" in types and "state" in types
    results = [e for e in events if e["type"] == "tool_result"]
    assert [r["name"] for r in results] == ["update_plan", "lookup_facts", "update_business_model"]
    assert all(r["ok"] for r in results)
    lk = results[-1]["result"]["results"]["financials"]["likely"]
    assert lk["annual_profit"] == pytest.approx(438000 * 0.26)
    # append-only history: user, assistant(tool_use), user(tool_result) x2, assistant(text)
    roles = [m["role"] for m in s.messages]
    assert roles == ["user", "assistant", "user", "assistant", "user", "assistant"]
    ids = {b["tool_use_id"] for b in s.messages[2]["content"]}
    assert ids == {b.id for b in s.messages[1]["content"] if b.type == "tool_use"}
    assert json.loads(s.messages[2]["content"][1]["content"])["results"][0]["id"].startswith("EN-")
    assert s.plan[1]["status"] == "in_progress"
    assert events[-1]["text"].startswith("Assuming twenty bays")
    # optional features requested on the first call
    first = agent.client.messages.calls[0]
    assert first["speed"] == "fast" and first["fallbacks"] == "default"
    assert first["thinking"] == {"type": "adaptive", "display": "updates"}
    assert all(t.get("eager_input_streaming") for t in first["tools"])


def test_bad_request_disables_optional_feature_and_retries():
    agent = make_agent([bad_request("speed: fast mode is not available for this organization"),
                        text_reply("Hello again.")])
    s = Session(FACTS)
    events = run(agent, s, "hi")
    assert "fast" in agent.disabled
    assert "speed" not in agent.client.messages.calls[1]
    assert events[-1]["text"] == "Hello again."
    assert [m["role"] for m in s.messages] == ["user", "assistant"]


def test_unrecoverable_error_is_spoken_and_history_stays_valid():
    agent = make_agent([bad_request("x")] * 2 + [text_reply("Back now.")])  # 1st: all optional features off; 2nd: give up
    s = Session(FACTS)
    events = run(agent, s, "hello")
    err = [e for e in events if e["type"] == "error"]
    assert err and err[0]["message"]
    assert agent.disabled == {"fast", "notes", "fallback"}
    # next turn still works (two user messages in a row are merged by the API)
    events = run(agent, s, "hello again")
    assert events[-1]["text"] == "Back now."
    assert [m["role"] for m in s.messages] == ["user", "user", "assistant"]


def test_missing_credentials_is_explained_and_turn_ends():
    agent = make_agent([TypeError("Could not resolve authentication method. Expected one of api_key, ...")])
    events = run(agent, Session(FACTS), "hello")
    err = next(e for e in events if e["type"] == "error")
    assert err["kind"] == "auth" and "API key" in err["message"]
    assert events[-1]["type"] == "turn_end"


def test_invalid_tool_input_returns_error_result_and_continues():
    agent = make_agent([
        tool_reply(("calculate", {"calculations": "1+1"})),
        text_reply("Let me redo that."),
    ])
    s = Session(FACTS)
    events = run(agent, s, "what is one plus one")
    res = next(e for e in events if e["type"] == "tool_result")
    assert not res["ok"]
    assert s.messages[2]["content"][0]["is_error"] is True
    assert events[-1]["text"] == "Let me redo that."


def test_interrupt_discards_partial_reply():
    s = Session(FACTS)
    msg, events = text_reply("This is a long answer that gets interrupted by the entrepreneur")
    stream_item = (msg, events)
    agent = make_agent([stream_item])

    def interrupt_on_delta(event):
        if getattr(event, "type", "") == "content_block_delta":
            s.interrupt.set()

    agent.client.messages.script[0] = (msg, events)
    original = agent.client.messages.stream

    def stream(**params):
        st = original(**params)
        st.on_event = interrupt_on_delta
        return st

    agent.client.messages.stream = stream
    out = run(agent, s, "tell me everything")
    assert any(e["type"] == "note" and "interrupted" in e["delta"] for e in out)
    assert [m["role"] for m in s.messages] == ["user"]


def test_refinement_turn_updates_existing_model():
    agent = make_agent([
        tool_reply(("update_business_model", MODEL_UPDATE)),
        text_reply("Done."),
        tool_reply(("update_business_model", {"reason": "budget cut to 300k",
                                              "inputs": [{"name": "capex_total", "likely": 300000, "source": "user"}]})),
        text_reply("Payback halves."),
    ])
    s = Session(FACTS)
    run(agent, s, "build it")
    events = run(agent, s, "actually my budget is only 300 thousand")
    res = next(e for e in events if e["type"] == "tool_result")["result"]
    assert {"metric": "capex", "before": 600000, "after": 300000} in res["recalculated_vs_previous"]
    assert s.model.history[-1]["reason"] == "budget cut to 300k"
    assert len(s.model.variants["baseline"].lines) == 3  # nothing rebuilt


def test_server_streams_events(monkeypatch):
    from fastapi.testclient import TestClient

    from greenventure import server

    monkeypatch.setattr(server, "_agent", make_agent([text_reply("Tell me more about your customers.")]))
    client = TestClient(server.app)
    assert client.get("/api/health").json()["fact_sheet_entries"] >= 15
    with client.stream("POST", "/api/chat", json={"text": "I want to open a cafe"}) as r:
        events = [json.loads(line[6:]) for line in r.iter_lines() if line.startswith("data: ")]
    assert events[0]["type"] == "session"
    assert events[-1]["type"] == "turn_end" and "customers" in events[-1]["text"]
    sid = events[0]["session_id"]
    state = client.get(f"/api/state?session_id={sid}").json()
    assert state["transcript"][0]["text"] == "I want to open a cafe"
    assert client.get("/").status_code == 200
