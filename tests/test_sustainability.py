"""Tests for the sustainability scorecard, the what-if sandbox and demo mode."""

from pathlib import Path

import pytest

from greenventure.demo import load_demo
from greenventure.session import Session
from greenventure.tools import run_tool, validate_input
from greenventure.tools.business_model import BusinessModel, sustainability_band
from greenventure.tools.facts import FactStore

ROOT = Path(__file__).resolve().parent.parent
ALLOW = lambda s: (True, s.split(":")[0], "")  # noqa: E731


def small_model():
    bm = BusinessModel()
    bm.update({
        "inputs": [
            {"name": "units", "likely": 100, "pessimistic": 80, "optimistic": 120, "source": "user"},
            {"name": "price", "likely": 10, "source": "user"},
            {"name": "kwh_unit", "likely": 2, "source": "user"},
        ],
        "lines": [
            {"id": "sales", "kind": "revenue", "formula": "units * price"},
            {"id": "kit", "kind": "capex", "formula": "500"},
            {"id": "power", "kind": "opex", "formula": "units * kwh_unit * 0.44"},
            {"id": "kwh", "kind": "impact", "category": "energy", "formula": "units * kwh_unit", "unit": "kWh"},
        ],
    }, ALLOW)
    return bm


@pytest.mark.parametrize("score,status", [(100, "good"), (75, "good"), (74.9, "warning"), (50, "warning"),
                                          (49, "serious"), (25, "serious"), (24, "critical"), (0, "critical")])
def test_bands(score, status):
    assert sustainability_band(score)[0] == status


def test_rating_scorecard_and_hotspots():
    bm = small_model()
    out = bm.rate_sustainability({"ratings": [
        {"dimension": "energy", "score": 30, "rationale": "200 kWh per year from the grid", "evidence": ["kwh"]},
        {"dimension": "water", "score": 80, "rationale": "No water used in the process at all", "evidence": ["user"]},
    ]}, ALLOW)
    sc = out["scorecard"]
    assert out["applied"] == ["energy", "water"]
    assert sc["overall"] == 55 and sc["overall_status"] == "warning"
    assert [h["dimension"] for h in sc["hotspots"]] == ["energy"]
    assert "carbon" in sc["unrated"]
    assert bm.to_dict()["variants"]["baseline"]["sustainability"]["overall"] == 55
    assert bm.history[-1]["metric_deltas"][0]["metric"] == "sustainability_energy"


def test_rating_rejects_bad_items_but_keeps_good_ones():
    bm = small_model()
    out = bm.rate_sustainability({"ratings": [
        {"dimension": "energy", "score": 130, "rationale": "far too high a score here", "evidence": ["kwh"]},
        {"dimension": "vibes", "score": 50, "rationale": "not a real dimension at all", "evidence": ["kwh"]},
        {"dimension": "water", "score": 60, "rationale": "short", "evidence": ["kwh"]},
        {"dimension": "waste", "score": 60, "rationale": "Nothing is thrown away by design", "evidence": []},
        {"dimension": "carbon", "score": 40, "rationale": "Grid power for 200 kWh per year", "evidence": ["kwh"]},
    ]}, ALLOW)
    assert out["applied"] == ["carbon"]
    assert {r["item"] for r in out["rejected"]} == {"energy", "vibes", "water", "waste"}


def test_rating_evidence_is_checked_against_session_sources():
    session = Session(FactStore.from_directory(ROOT / "data" / "facts"))
    session.model = small_model()
    out = session.model.rate_sustainability({"ratings": [
        {"dimension": "carbon", "score": 40, "rationale": "Grid electricity at the DEWA factor", "evidence": ["fact:NOPE-99"]},
        {"dimension": "energy", "score": 40, "rationale": "Grid electricity at the DEWA factor", "evidence": ["fact:EN-03", "kwh"]},
        {"dimension": "water", "score": 40, "rationale": "Pretend page about water use", "evidence": ["web:https://never.seen/x"]},
    ]}, session.validate_source)
    assert out["applied"] == ["energy"]


def test_rating_unknown_variant_and_new_variant_starts_unrated():
    bm = small_model()
    with pytest.raises(ValueError):
        bm.rate_sustainability({"variant": "greener", "ratings": []}, ALLOW)
    bm.rate_sustainability({"ratings": [{"dimension": "energy", "score": 30, "rationale": "200 kWh per year from grid",
                                         "evidence": ["kwh"]}]}, ALLOW)
    bm.update({"variant": "greener", "copy_from": "baseline",
               "inputs": [{"name": "kwh_unit", "likely": 1, "source": "user"}]}, ALLOW)
    assert bm.to_dict()["variants"]["greener"]["sustainability"]["overall"] is None
    out = bm.rate_sustainability({"variant": "greener", "ratings": [
        {"dimension": "energy", "score": 60, "rationale": "Half the kWh of the baseline", "evidence": ["kwh"]}]}, ALLOW)
    assert out["vs_baseline"] == [{"dimension": "energy", "baseline": 30, "variant": 60}]


def test_what_if_does_not_change_model():
    bm = small_model()
    before = bm.to_dict()
    out = bm.what_if("baseline", {"price": 12, "units": 50})
    assert out["financials"]["annual_revenue"] == 600
    assert out["impacts"][0]["likely"] == 100
    assert bm.to_dict() == before
    with pytest.raises(ValueError):
        bm.what_if("baseline", {"nope": 1})


def test_rate_tool_dispatch():
    import asyncio
    session = Session(FactStore.from_directory(ROOT / "data" / "facts"))
    session.model = small_model()
    assert validate_input("rate_sustainability", {"ratings": [{"dimension": "energy"}]})  # missing fields
    result, is_error = asyncio.run(run_tool("rate_sustainability", {"ratings": [
        {"dimension": "energy", "score": 30, "rationale": "200 kWh per year from the grid", "evidence": ["kwh"]}]}, session))
    assert not is_error and result["scorecard"]["overall"] == 30


def test_demo_loads_cleanly():
    session = Session(FactStore.from_directory(ROOT / "data" / "facts"))
    load_demo(session)
    variants = session.model.to_dict()["variants"]
    base, green = variants["baseline"], variants["greener"]
    assert not base["results"].get("formula_errors") and not green["results"].get("formula_errors")
    assert base["results"]["financials"]["likely"]["annual_profit"] > 0
    assert green["sustainability"]["overall"] > base["sustainability"]["overall"]
    assert {h["dimension"] for h in base["sustainability"]["hotspots"]} >= {"water", "carbon"}
