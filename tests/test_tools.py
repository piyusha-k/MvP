"""Unit tests for the deterministic tools: calculator, business-model engine, fact sheet, citation checks."""

import asyncio
from pathlib import Path

import pytest

from greenventure.session import Session
from greenventure.tools import run_tool, validate_input
from greenventure.tools.business_model import BusinessModel
from greenventure.tools.calculator import CalculationError, evaluate
from greenventure.tools.facts import FactStore

ROOT = Path(__file__).resolve().parent.parent


# ------------------------------------------------------------------ calculator
@pytest.mark.parametrize("expr,expected", [
    ("2 + 3 * 4", 14),
    ("1,200 * 20%", 240),
    ("2^3", 8),
    ("(38 + 6) / 100", 0.44),
    ("max(1, 5, 3)", 5),
    ("round(10 / 3, 2)", 3.33),
    ("1000 / 4.54609", 219.96924),
])
def test_calculator(expr, expected):
    assert evaluate(expr) == pytest.approx(expected, rel=1e-6)


@pytest.mark.parametrize("expr", [
    "__import__('os').system('ls')", "open('x')", "a.b", "1/0", "10**1000", "lambda: 1", "[1, 2]",
])
def test_calculator_rejects_unsafe_or_invalid(expr):
    with pytest.raises(CalculationError):
        evaluate(expr)


def test_calculator_variables():
    assert evaluate("kwh * price", {"kwh": 1000, "price": 0.44}) == pytest.approx(440)


# -------------------------------------------------------------- business model
ALLOW = lambda s: (True, s.split(":")[0], "")  # noqa: E731


def ev_model():
    bm = BusinessModel()
    out = bm.update({
        "profile": {"idea": "EV charging at a mall", "location": "Dubai"},
        "inputs": [
            {"name": "bays", "likely": 20, "source": "user", "unit": "bays"},
            {"name": "sessions", "likely": 3, "pessimistic": 1.5, "optimistic": 5, "source": "assumption",
             "note": "mall dwell time"},
            {"name": "kwh_session", "likely": 20, "source": "user"},
            {"name": "sell", "likely": 0.70, "source": "fact:EN-04"},
            {"name": "buy", "likely": 0.44, "pessimistic": 0.50, "optimistic": 0.40, "source": "fact:EN-01"},
            {"name": "charger", "likely": 30000, "pessimistic": 40000, "optimistic": 25000, "source": "assumption",
             "note": "installer quote range"},
            {"name": "ef", "likely": 0.4041, "source": "fact:EN-03"},
        ],
        "lines": [
            {"id": "kwh_year", "kind": "metric", "formula": "bays * sessions * 365 * kwh_session", "unit": "kWh"},
            {"id": "chargers", "kind": "capex", "formula": "bays * charger"},
            {"id": "sales", "kind": "revenue", "formula": "kwh_year * sell"},
            {"id": "power", "kind": "opex", "formula": "kwh_year * buy"},
            {"id": "co2", "kind": "impact", "category": "carbon", "formula": "kwh_year * ef / 1000", "unit": "t CO2e"},
        ],
    }, ALLOW)
    return bm, out


def test_business_model_numbers_are_exact():
    _, out = ev_model()
    lk = out["results"]["financials"]["likely"]
    kwh = 20 * 3 * 365 * 20
    assert lk["annual_revenue"] == pytest.approx(kwh * 0.70)
    assert lk["annual_opex"] == pytest.approx(kwh * 0.44)
    assert lk["annual_profit"] == pytest.approx(kwh * (0.70 - 0.44))
    assert lk["capex"] == 600000
    assert lk["payback_years"] == pytest.approx(round(600000 / (kwh * 0.26), 2))
    pess = out["results"]["financials"]["pessimistic"]
    assert pess["annual_profit"] == pytest.approx(20 * 1.5 * 365 * 20 * (0.70 - 0.50))
    assert pess["capex"] == 800000
    co2 = out["results"]["impacts"][0]
    assert co2["likely"] == pytest.approx(round(kwh * 0.4041 / 1000, 2))
    assert out["results"]["top_drivers"][0]["input"] == "sessions"
    assert out["results"]["unconfirmed_assumptions"][0]["name"] in ("sessions", "charger")


def test_refinement_updates_and_logs_delta():
    bm, first = ev_model()
    out = bm.update({"reason": "budget cut", "inputs": [{"name": "bays", "likely": 10, "source": "user"}]}, ALLOW)
    assert any("changed bays: 20 bays -> 10" in c for c in out["changes_applied"])
    capex = next(d for d in out["recalculated_vs_previous"] if d["metric"] == "capex")
    assert (capex["before"], capex["after"]) == (600000, 300000)
    assert bm.history[-1]["reason"] == "budget cut"
    # other inputs untouched: no rebuild
    assert bm.variants["baseline"].inputs["sell"].likely == 0.70


def test_greener_variant_compares_with_baseline():
    bm, _ = ev_model()
    out = bm.update({"variant": "greener", "copy_from": "baseline", "variant_description": "solar canopy",
                     "inputs": [{"name": "ef", "likely": 0.1, "source": "calc", "note": "solar share"}]}, ALLOW)
    imp = out["comparison_to_baseline"]["impacts_likely"][0]
    assert imp["change_pct"] == pytest.approx((0.1 - 0.4041) / 0.4041 * 100, abs=0.01)
    assert bm.variants["baseline"].inputs["ef"].likely == 0.4041


def test_loss_making_and_formula_errors_are_reported():
    bm = BusinessModel()
    out = bm.update({
        "inputs": [{"name": "price", "likely": 1, "source": "user"}],
        "lines": [{"id": "rev", "kind": "revenue", "formula": "price * 100"},
                  {"id": "cost", "kind": "opex", "formula": "price * 500"},
                  {"id": "bad", "kind": "opex", "formula": "unknown_thing * 2"}],
    }, ALLOW)
    lk = out["results"]["financials"]["likely"]
    assert lk["annual_profit"] == -400
    assert lk["payback_years"] is None and "loses money" in lk["payback_note"]
    assert "bad" in out["results"]["formula_errors"]
    assert any("loss-making" in w for w in out["results"]["warnings"])


def test_assumption_without_note_is_rejected():
    bm = BusinessModel()
    out = bm.update({"inputs": [{"name": "x", "likely": 1, "source": "assumption"}]}, ALLOW)
    assert out["rejected"][0]["item"] == "x"
    assert "x" not in bm.variants["baseline"].inputs


# ------------------------------------------------------------------ fact sheet
def test_starter_fact_sheet_loads_and_searches():
    facts = FactStore.from_directory(ROOT / "data" / "facts")
    assert len(facts) >= 15
    assert facts.get("en-01").url.startswith("https://")
    top = facts.search("how much does electricity cost per kWh for a business in Dubai", 3)
    assert "EN-01" in [r["id"] for r in top]
    assert facts.search("grid emission factor carbon")[0]["id"] == "EN-03"
    assert facts.search("plastic cups ban")[0]["id"] == "WS-01"
    assert "EN-02: DEWA electricity fuel surcharge" in facts.index_text()


def test_pdf_fact_sheet_is_chunked(tmp_path):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    pdf = tmp_path / "Official Fact Sheet.pdf"
    c = canvas.Canvas(str(pdf), pagesize=A4)
    y = 800
    for line in ["Idea 1: Solar car wash.", "Water use per wash is 150 litres.", "",
                 "Idea 2: Rooftop farm.", "Lettuce sells for AED 12 per kg."]:
        c.drawString(50, y, line)
        y -= 20
    c.save()
    store = FactStore.from_directory(tmp_path)
    assert len(store) >= 1
    hit = store.search("car wash water per wash")[0]
    assert hit["id"].startswith("OFS-P1") and "150 litres" in hit["text"]


# --------------------------------------------------------- citations & dispatch
def session():
    return Session(FactStore.from_directory(ROOT / "data" / "facts"))


def test_citations_are_checked_against_evidence():
    s = session()
    assert s.validate_source("fact:EN-01")[0]
    assert s.validate_source("fact:EN-01, EN-02")[0]
    ok, _, msg = s.validate_source("fact:ZZ-99")
    assert not ok and "ZZ-99" in msg
    ok, _, msg = s.validate_source("web:https://example.com/tariffs")
    assert not ok and "not retrieved" in msg
    s.remember_url("https://example.com/tariffs/")
    assert s.validate_source("web:https://example.com/tariffs")[0]
    assert not s.validate_source("my memory")[0]


def test_dispatch_validates_inputs_and_never_raises():
    s = session()
    assert validate_input("calculate", {"calculations": "oops"})
    result, is_error = asyncio.run(run_tool("calculate", {"calculations": "oops"}, s))
    assert is_error and "problems" in result
    result, is_error = asyncio.run(run_tool("calculate", {"calculations": [
        {"label": "kWh", "expression": "20 * 3 * 365 * 20", "name": "kwh"},
        {"label": "revenue", "expression": "kwh * 0.7"}]}, s))
    assert not is_error and result["results"][1]["result"] == pytest.approx(306600)
    result, is_error = asyncio.run(run_tool("update_business_model", {
        "inputs": [{"name": "tariff", "likely": 0.44, "source": "web:https://never-seen.example"}]}, s))
    assert not is_error and result["rejected"][0]["item"] == "tariff"
    result, is_error = asyncio.run(run_tool("lookup_facts", {"query": "landfill fee"}, s))
    assert result["results"][0]["id"] == "WS-02" and "WS-02" in s.facts_used


def test_web_search_failure_is_reported_not_raised(monkeypatch):
    from greenventure import tools as tools_mod
    from greenventure.tools.search import ToolUnavailable

    async def boom(query):
        raise ToolUnavailable("Web search unavailable (offline)")

    monkeypatch.setattr(tools_mod, "web_search", boom)
    result, is_error = asyncio.run(run_tool("web_search", {"query": "x"}, session()))
    assert is_error and "Do not guess" in result["what_to_do"]


# --------------------------------------------------------------- sources line
def _entry(name, args, result, ok=True):
    return {"name": name, "ok": ok, "input": args, "result": result}


def test_reply_sources_order_dedupe_and_count():
    s = session()
    s.remember_url("https://www.dm.gov.ae/plastics")
    entries = [
        _entry("update_plan", {"steps": []}, {"ok": True}),
        _entry("lookup_facts", {"query": "plastic ban"}, {"results": [{"id": "WS-01"}, {"id": "WS-02"}]}),
        _entry("read_webpage", {"url": "https://www.dm.gov.ae/plastics"},
               {"url": "https://www.dm.gov.ae/plastics", "title": "Plastic ban, final phase"}),
        _entry("update_business_model", {"inputs": [
            {"name": "tariff", "likely": 0.38, "source": "fact:EN-01"},
            {"name": "fee", "likely": 1, "source": "web:https://www.dm.gov.ae/plastics"},
            {"name": "ban", "likely": 1, "source": "fact:WS-01"},
        ]}, {"variant": "baseline"}),
    ]
    out = s.reply_sources(entries)
    assert out["tools_used"] == 4
    # cited first (EN-01, the page, WS-01), then nothing new from reading or lookup: no duplicates
    assert [(i["kind"], i["id"] or i["publisher"]) for i in out["items"]] == [
        ("fact", "EN-01"), ("web", "dm.gov.ae"), ("fact", "WS-01")]
    assert out["items"][2]["label"].startswith("UAE ban on single-use plastic")


def test_reply_sources_skip_unverified_and_failed():
    s = session()
    entries = [
        _entry("update_business_model", {"inputs": [
            {"name": "x", "likely": 1, "source": "fact:ZZ-99"},             # not in the fact sheet
            {"name": "y", "likely": 1, "source": "web:https://made.up/x"},   # never retrieved
        ]}, {}),
        _entry("lookup_facts", {"query": "x"}, {"error": "boom"}, ok=False),
        _entry("web_search", {"query": "x"}, {"results": [{"url": "https://a.example"}]}),  # snippets only
    ]
    out = s.reply_sources(entries)
    assert out == {"items": [], "tools_used": 3}


def test_reply_sources_no_tools():
    assert session().reply_sources([]) == {"items": [], "tools_used": 0}


# ------------------------------------------------------------------ red flags
def _with_baseline(s):
    run_flag = lambda args: asyncio.run(run_tool("flag_risk", args, s))
    asyncio.run(run_tool("update_business_model", {"profile": {"idea": "plastic straws"}}, s))
    return run_flag


def test_flag_risk_law_needs_a_rule_and_shows_on_the_variant():
    s = session()
    flag = _with_baseline(s)
    out, err = flag({"flags": [{"kind": "law", "title": "Blocked by law", "source": "assumption",
                                "detail": "Single-use plastic straws are banned in the UAE from 2026."}]})
    assert err and "fact:<ID> or web:<URL>" in out["rejected"][0]["reason"]
    out, err = flag({"flags": [{"kind": "law", "title": "Blocked by law", "source": "fact:WS-01",
                                "detail": "Single-use plastic straws are banned in the UAE from 2026."}]})
    assert not err and out["raised"] == ["blocked_by_law"]
    f = s.model.to_dict()["variants"]["baseline"]["red_flags"][0]
    assert (f["severity"], f["source"], f["auto"]) == ("blocker", "fact:WS-01", False)
    assert s.model.history[-1]["changes"] == ["red flag raised: blocked_by_law"]
    out, err = flag({"clear": ["Blocked by law"]})
    assert not err and out["cleared"] == ["blocked_by_law"] and out["red_flags"] == []


def test_flag_risk_rejects_unknown_variant_and_bad_kind():
    s = session()
    out, err = asyncio.run(run_tool("flag_risk", {"variant": "greener", "flags": []}, s))
    assert err and "does not exist" in out["error"]
    flag = _with_baseline(s)
    out, err = flag({"flags": [{"kind": "money", "title": "Too dear", "source": "user",
                                "detail": "The entrepreneur cannot raise the money."}]})
    assert err and "nothing was run" in out["error"]           # money flags are automatic, not the agent's


def test_money_flags_come_from_the_numbers_and_greener_starts_clean():
    from greenventure.demo import load_demo
    s = session()
    load_demo(s)
    flags = s.model.to_dict()["variants"]["baseline"]["red_flags"]
    assert [f["title"] for f in flags] == ["Loses money in the pessimistic case"]
    assert "AED -184,570" in flags[0]["detail"] and flags[0]["auto"]
    asyncio.run(run_tool("flag_risk", {"flags": [{"kind": "law", "title": "Needs a car-wash permit",
        "severity": "warning", "source": "fact:WA-01", "detail": "Mobile washing needs a municipality permit."}]}, s))
    flags = s.model.to_dict()["variants"]["baseline"]["red_flags"]
    assert [f["kind"] for f in flags] == ["law", "money"]       # same severity: law before money
    assert all(f["auto"] for f in s.model.to_dict()["variants"]["greener"]["red_flags"])


# -------------------------------------------------------------------- progress
def _stages(s):
    return {x["key"]: x["status"] for x in s.dashboard()["progress"]["stages"]}


def test_progress_follows_the_evidence_on_the_board():
    s = session()
    assert _stages(s)["questions"] == "current"
    s.transcript.append({"role": "user", "text": "I want to sell plastic straws"})
    assert _stages(s)["questions"] == "current"          # still asking until the advisor moves on
    asyncio.run(run_tool("lookup_facts", {"query": "plastic ban"}, s))
    st = _stages(s)
    assert (st["questions"], st["research"], st["money"]) == ("done", "done", "current")


def test_progress_marks_passed_over_stages_skipped_and_demo_waits_for_the_plan():
    s = session()
    asyncio.run(run_tool("update_business_model", {
        "profile": {"idea": "x"},
        "inputs": [{"name": "n", "likely": 10, "source": "user"}],
        "lines": [{"id": "sales", "kind": "revenue", "formula": "n * 5"}]}, s))
    st = _stages(s)
    assert (st["research"], st["money"], st["nature"]) == ("skipped", "done", "current")
    from greenventure.demo import load_demo
    d = session()
    load_demo(d)
    st = _stages(d)
    assert st["greener"] == "done" and st["done"] == "current"  # last plan step is still in progress
    d.plan[-1]["status"] = "done"
    assert _stages(d)["done"] == "done"
