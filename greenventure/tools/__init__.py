"""Tool definitions (JSON schemas sent to Claude) and the dispatcher that runs them."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from .business_model import IMPACT_CATEGORIES, LINE_KINDS, SUSTAINABILITY_DIMENSIONS, SUSTAINABILITY_RUBRIC
from .calculator import CalculationError, evaluate, tidy
from .search import ToolUnavailable, read_webpage, web_search

if TYPE_CHECKING:  # pragma: no cover
    from ..session import Session

_SOURCE_HELP = (
    "Where the number comes from. One of: 'user' (the entrepreneur said it), 'fact:<ID>' (fact-sheet entry, "
    "e.g. fact:EN-01; several: fact:EN-01,EN-02), 'web:<URL>' (a URL returned by web_search/read_webpage in this "
    "conversation), 'calc' (derived from other figures; explain in note) or 'assumption' (your estimate; explain "
    "the basis in note and tell the entrepreneur it needs confirming). Unknown IDs or unretrieved URLs are rejected."
)

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "update_plan",
        "description": (
            "Record or update your step-by-step plan for helping this entrepreneur. It is shown on screen. "
            "Call it when you hear a new idea, and again whenever a step starts or finishes or the situation "
            "changes (new constraint, new information). Send the full list of steps every time."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "steps": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string", "description": "Short step, e.g. 'Estimate running costs'"},
                            "status": {"type": "string", "enum": ["pending", "in_progress", "done", "skipped"]},
                        },
                        "required": ["title", "status"],
                    },
                },
                "reason": {"type": "string", "description": "Why the plan changed (optional)."},
            },
            "required": ["steps"],
        },
    },
    {
        "name": "lookup_facts",
        "description": (
            "Search the event fact sheet (the primary evidence source). Returns entries with an ID, the full text, "
            "and the publisher. Use it before any other source. Cite a figure from it as source 'fact:<ID>'. "
            "Search in plain words, e.g. 'commercial electricity tariff Dubai' or 'grid emission factor'."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "max_results": {"type": "integer", "minimum": 1, "maximum": 8},
            },
            "required": ["query"],
        },
    },
    {
        "name": "web_search",
        "description": (
            "Free web search for evidence the fact sheet does not have. Returns titles, URLs and snippets. "
            "Prefer official sources (government, utilities, regulators, UN, IEA, IPCC, peer-reviewed). "
            "Snippets are often incomplete: use read_webpage to confirm a figure before relying on it. "
            "May fail if the network is unavailable - then say so and fall back to the fact sheet or ask."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    },
    {
        "name": "read_webpage",
        "description": (
            "Download one web page or PDF and return the passages most relevant to `focus`, so you can quote a "
            "figure and name its publisher. Cite as 'web:<URL>'."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "focus": {"type": "string", "description": "Words describing the figure you need."},
            },
            "required": ["url", "focus"],
        },
    },
    {
        "name": "calculate",
        "description": (
            "Exact arithmetic. Use it for every derived number you mention outside the business model "
            "(conversions, percentages, per-unit figures, comparisons). Supports + - * / ** ( ), min, max, "
            "round, abs, sqrt, ceil, floor; '20%' means 0.2. Each calculation may name its result so later "
            "expressions in the same call can use it. Put a space after commas in function arguments."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "calculations": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "label": {"type": "string", "description": "What this is, e.g. 'water cost per m3'"},
                            "expression": {"type": "string", "description": "e.g. '0.044 * 219.969'"},
                            "name": {"type": "string", "description": "Optional variable name for later expressions"},
                        },
                        "required": ["label", "expression"],
                    },
                }
            },
            "required": ["calculations"],
        },
    },
    {
        "name": "update_business_model",
        "description": (
            "Create or change the business model, then recalculate everything. The model is a small spreadsheet: "
            "INPUTS are sourced numbers with a range; LINES are formulas over inputs (and other line ids). "
            "Line kinds: capex (one-off investment), revenue (per year), opex (running cost per year), "
            "impact (environmental effect per year, with a category), metric (helper value, e.g. annual kWh). "
            "Returns pessimistic / likely / optimistic results: capex, annual revenue, annual opex, annual profit, "
            "margin, payback (years and months), impact values, the inputs that drive profit most, unconfirmed "
            "assumptions, warnings, and what changed since the last run. "
            "Send only what is new or changed; existing inputs and lines are kept. To refine after the "
            "entrepreneur changes something, update just the affected inputs (with reason) - do not rebuild. "
            "For the greener alternative use variant 'greener' with copy_from 'baseline' and change only what "
            "differs; the result then includes a comparison with the baseline. "
            "Ranges: 'pessimistic' is the value that is WORSE for the business (lower demand or price, higher "
            "cost); 'optimistic' is BETTER for the business. Omit both if the figure is fixed."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "variant": {"type": "string", "description": "'baseline' (default) or e.g. 'greener'"},
                "copy_from": {"type": "string", "description": "When creating a new variant, copy this one first"},
                "variant_description": {"type": "string", "description": "For alternatives: what is different"},
                "reason": {"type": "string", "description": "Why this update, e.g. 'budget cut to AED 150k'"},
                "profile": {
                    "type": "object",
                    "description": "Business model canvas, shared by all variants. Send only fields that change.",
                    "properties": {
                        "idea": {"type": "string"},
                        "location": {"type": "string"},
                        "customers": {"type": "string", "description": "Who pays, and why"},
                        "value_proposition": {"type": "string"},
                        "revenue_model": {"type": "string", "description": "How it makes money"},
                        "currency": {"type": "string", "description": "Default AED"},
                        "environmental_verdict": {
                            "type": "string",
                            "description": "Honest one-paragraph verdict on the impact on nature, incl. trade-offs",
                        },
                    },
                },
                "inputs": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string", "description": "snake_case variable name used in formulas"},
                            "label": {"type": "string"},
                            "unit": {"type": "string", "description": "e.g. 'AED/kWh', 'sessions/day'"},
                            "likely": {"type": "number"},
                            "pessimistic": {"type": "number"},
                            "optimistic": {"type": "number"},
                            "source": {"type": "string", "description": _SOURCE_HELP},
                            "note": {"type": "string", "description": "Exact origin of the figure or basis of the assumption"},
                        },
                        "required": ["name", "likely", "source"],
                    },
                },
                "lines": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string", "description": "snake_case id (can be used in other formulas)"},
                            "kind": {"type": "string", "enum": list(LINE_KINDS)},
                            "label": {"type": "string"},
                            "formula": {"type": "string", "description": "e.g. 'bays * sessions_per_bay_day * 365 * kwh_per_session * price_per_kwh'"},
                            "unit": {"type": "string"},
                            "category": {"type": "string", "enum": list(IMPACT_CATEGORIES), "description": "Required for impact lines"},
                        },
                        "required": ["id", "kind", "formula"],
                    },
                },
                "remove": {"type": "array", "items": {"type": "string"}, "description": "Input names or line ids to delete"},
            },
        },
    },
]

TOOL_SCHEMAS.append({
    "name": "rate_sustainability",
    "description": (
        "Rate how sustainable one variant of the business is, per dimension, for the Sustainability Scorecard the "
        "entrepreneur sees as a chart. Call it after the impact lines exist (for the baseline, then for the greener "
        "variant), and again whenever a change moves an impact. " + SUSTAINABILITY_RUBRIC + " "
        "Each rating needs a rationale that names the numbers behind it, and evidence: impact or metric line ids of "
        "this variant and/or sources (fact:<ID>, web:<URL>, user, assumption). Rate every dimension you can justify; "
        "a dimension that does not apply to this business (e.g. biodiversity for an office service) may be skipped. "
        "Returns the scorecard with the overall score and hotspots (dimensions below 50) - mention the hotspots."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "variant": {"type": "string", "description": "'baseline' (default) or e.g. 'greener'"},
            "reason": {"type": "string"},
            "ratings": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "dimension": {"type": "string", "enum": list(SUSTAINABILITY_DIMENSIONS)},
                        "score": {"type": "number", "description": "0-100 on the rubric"},
                        "rationale": {"type": "string", "description": "One or two sentences citing the numbers"},
                        "evidence": {"type": "array", "items": {"type": "string"},
                                     "description": "Line ids of this variant and/or sources"},
                        "improvement": {"type": "string", "description": "The single change that would raise it most"},
                    },
                    "required": ["dimension", "score", "rationale", "evidence"],
                },
            },
        },
        "required": ["ratings"],
    },
})

TOOL_SCHEMAS.append({
    "name": "flag_risk",
    "description": (
        "Raise or clear a red flag on one variant: a show-stopper the entrepreneur must see before anything else, "
        "shown as a red banner on the business model. Use it when the idea (or part of it) is illegal or banned "
        "(kind 'law', e.g. title 'Blocked by law'), unsafe (kind 'safety'), seriously harms nature ('nature'), "
        "or another deal-breaker ('other'). Every flag needs a source: law and safety flags must cite the rule "
        "with fact:<ID> or web:<URL>. Money-loss flags are added automatically from the numbers - do not raise "
        "them. Flags belong to one variant: a greener variant starts with none, so clear or don't re-raise a "
        "problem the new design fixes. Clear a flag by its title when it no longer applies."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "variant": {"type": "string", "description": "'baseline' (default) or e.g. 'greener'"},
            "reason": {"type": "string"},
            "flags": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "kind": {"type": "string", "enum": ["law", "safety", "nature", "other"]},
                        "title": {"type": "string", "description": "Short banner text, e.g. 'Blocked by law'"},
                        "detail": {"type": "string",
                                   "description": "One sentence: the rule or number, from when, and what it means"},
                        "source": {"type": "string", "description": _SOURCE_HELP},
                        "severity": {"type": "string", "enum": ["blocker", "warning"],
                                     "description": "blocker = cannot go ahead as designed (default for law)"},
                    },
                    "required": ["kind", "title", "detail", "source"],
                },
            },
            "clear": {"type": "array", "items": {"type": "string"},
                      "description": "Titles (or ids) of flags that no longer apply"},
        },
    },
})

TOOL_NAMES = {t["name"] for t in TOOL_SCHEMAS}


def tool_definitions(eager_input_streaming: bool = True) -> list[dict[str, Any]]:
    """Tool list for the API request (deterministic order keeps the prompt cache warm)."""
    tools = []
    for t in TOOL_SCHEMAS:
        d = dict(t)
        if eager_input_streaming:
            d["eager_input_streaming"] = True
        tools.append(d)
    return tools


# ------------------------------------------------------------------- validation
def _check(args: Any, schema: dict[str, Any], path: str = "input") -> list[str]:
    """Minimal JSON-schema check (types, required, enums). Eager input streaming means the
    API does not validate tool inputs for us, so we never run a tool on malformed input."""
    errors: list[str] = []
    typ = schema.get("type")
    py = {"object": dict, "array": list, "string": str, "integer": int, "number": (int, float), "boolean": bool}
    if typ and not isinstance(args, py[typ]) or (typ in ("number", "integer") and isinstance(args, bool)):
        # numbers sent as strings ("1,200") are tolerated: the engine parses them
        if not (typ == "number" and isinstance(args, str)):
            return [f"{path} should be {typ}"]
    if "enum" in schema and args not in schema["enum"]:
        errors.append(f"{path} must be one of {schema['enum']}")
    if typ == "object" and isinstance(args, dict):
        for req in schema.get("required", []):
            if req not in args:
                errors.append(f"{path}.{req} is required")
        for key, sub in schema.get("properties", {}).items():
            if key in args and args[key] is not None:
                errors += _check(args[key], sub, f"{path}.{key}")
    if typ == "array" and isinstance(args, list) and "items" in schema:
        for i, item in enumerate(args):
            errors += _check(item, schema["items"], f"{path}[{i}]")
    return errors


def validate_input(name: str, args: Any) -> list[str]:
    schema = next((t["input_schema"] for t in TOOL_SCHEMAS if t["name"] == name), None)
    if schema is None:
        return [f"unknown tool '{name}'"]
    return _check(args, schema)


# --------------------------------------------------------------------- dispatch
async def run_tool(name: str, args: dict[str, Any], session: "Session") -> tuple[dict[str, Any], bool]:
    """Run one tool. Returns (result, is_error). Never raises: failures become error results
    the agent can explain to the entrepreneur instead of guessing."""
    problems = validate_input(name, args)
    if problems:
        return {"error": "Invalid tool input - nothing was run.", "problems": problems,
                "INVALID_INPUT": json.dumps(args)[:2000]}, True
    try:
        if name == "update_plan":
            session.plan = [{"title": s["title"], "status": s["status"]} for s in args["steps"]]
            return {"ok": True, "steps": len(session.plan)}, False

        if name == "lookup_facts":
            hits = session.facts.search(args["query"], int(args.get("max_results") or 4))
            for h in hits:
                session.facts_used.add(h["id"])
            if not hits:
                return {"results": [], "note": "Nothing in the fact sheet matches. Try other words, use web_search, "
                        "or ask the entrepreneur. Do not invent the figure."}, False
            return {"results": hits, "cite_as": "fact:<ID>"}, False

        if name == "web_search":
            out = await web_search(args["query"])
            for r in out["results"]:
                session.remember_url(r["url"])
            out["cite_as"] = "web:<URL> - confirm the figure with read_webpage first if the snippet is unclear"
            return out, False

        if name == "read_webpage":
            out = await read_webpage(args["url"], args.get("focus", ""))
            session.remember_url(out["url"])
            session.remember_url(out["requested_url"])
            return out, False

        if name == "calculate":
            scope: dict[str, float] = {}
            results = []
            for calc in args["calculations"]:
                try:
                    value = evaluate(calc["expression"], scope)
                    if calc.get("name"):
                        scope[calc["name"]] = value
                    results.append({"label": calc["label"], "expression": calc["expression"], "result": tidy(value)})
                except CalculationError as exc:
                    results.append({"label": calc["label"], "expression": calc["expression"], "error": str(exc)})
            session.calculations.extend(results)
            return {"results": results}, any("error" in r for r in results)

        if name == "update_business_model":
            out = session.model.update(args, session.validate_source)
            return out, False

        if name == "rate_sustainability":
            out = session.model.rate_sustainability(args, session.validate_source)
            return out, bool(out.get("rejected")) and not out.get("applied")

        if name == "flag_risk":
            out = session.model.flag_risks(args, session.validate_source)
            return out, bool(out.get("rejected")) and not (out["raised"] or out["cleared"])

        return {"error": f"Unknown tool {name}"}, True
    except ToolUnavailable as exc:
        return {"error": str(exc), "what_to_do": "Tell the entrepreneur this lookup failed. Use the fact sheet, ask "
                "them, or label an assumption clearly. Do not guess."}, True
    except ValueError as exc:
        return {"error": str(exc)}, True
    except Exception as exc:  # last-resort guard: a tool bug must not crash the conversation
        return {"error": f"Tool '{name}' failed unexpectedly: {type(exc).__name__}: {exc}"}, True


def summarise(name: str, args: dict[str, Any], result: dict[str, Any], is_error: bool) -> str:
    """One-line human summary for the activity feed on screen."""
    if is_error:
        return f"failed: {result.get('error', 'error')}"[:160]
    if name == "update_plan":
        return f"{len(args.get('steps', []))} steps"
    if name == "lookup_facts":
        ids = [r["id"] for r in result.get("results", [])]
        return f"'{args.get('query')}' -> " + (", ".join(ids) if ids else "no match")
    if name == "web_search":
        return f"'{args.get('query')}' -> {len(result.get('results', []))} results ({result.get('provider', '')})"
    if name == "read_webpage":
        return f"{result.get('publisher_domain')} - {len(result.get('passages', []))} passages"
    if name == "calculate":
        return "; ".join(f"{r['label']} = {r.get('result', r.get('error'))}" for r in result.get("results", []))[:200]
    if name == "update_business_model":
        lk = result.get("results", {}).get("financials", {}).get("likely", {})
        cur = result.get("currency", "AED")
        parts = [f"{result.get('variant')} r{result.get('revision')}"]
        if lk.get("annual_profit") is not None:
            parts.append(f"likely profit {cur} {lk['annual_profit']:,.0f}/yr")
        if lk.get("payback_years") is not None:
            parts.append(f"payback {lk['payback_years']} yrs")
        if result.get("rejected"):
            parts.append(f"{len(result['rejected'])} rejected")
        return ", ".join(parts)
    if name == "rate_sustainability":
        sc = result.get("scorecard", {})
        parts = [f"{result.get('variant')}: overall {sc.get('overall')}/100"]
        if sc.get("hotspots"):
            parts.append("hotspots " + ", ".join(h["dimension"] for h in sc["hotspots"]))
        if result.get("rejected"):
            parts.append(f"{len(result['rejected'])} rejected")
        return ", ".join(parts)
    if name == "flag_risk":
        parts = [f"{result.get('variant')}: "]
        parts.append(", ".join([f"raised {f}" for f in result.get("raised", [])]
                               + [f"cleared {f}" for f in result.get("cleared", [])]) or "no change")
        if result.get("rejected"):
            parts.append(f", {len(result['rejected'])} rejected")
        return "".join(parts)[:200]
    return ""
