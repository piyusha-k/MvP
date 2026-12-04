"""The business-model engine: a tiny, auditable spreadsheet.

The agent never writes numbers into its answer directly. It records *inputs*
(each with a value range and a source) and *lines* (formulas over those
inputs). This module evaluates every line for three cases, works out profit,
margin and payback, ranks which inputs drive the result, and records a diff
every time something changes. That is what makes "iterative refinement"
real: a new budget or location changes one input, everything downstream is
recalculated, and the change log shows old -> new.

Cases
-----
pessimistic : every input at the value that is worse for the business
likely      : the central estimate
optimistic  : every input at the value that is better for the business
"""

from __future__ import annotations

import copy
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Optional

from .calculator import CalculationError, evaluate, names_in, tidy

CASES = ("pessimistic", "likely", "optimistic")
LINE_KINDS = ("capex", "revenue", "opex", "impact", "metric")
IMPACT_CATEGORIES = ("energy", "water", "waste", "carbon", "end_of_life", "materials", "other")
SOURCE_KINDS = ("user", "fact", "web", "calc", "assumption")
_IDENT = re.compile(r"^[a-z][a-z0-9_]{0,40}$")

# validate_source(source) -> (ok, kind, message)
SourceValidator = Callable[[str], "tuple[bool, str, str]"]


@dataclass
class Input:
    name: str
    label: str
    unit: str
    likely: float
    pessimistic: float
    optimistic: float
    source: str
    source_kind: str
    note: str = ""

    def value(self, case: str) -> float:
        return getattr(self, case)


@dataclass
class Line:
    id: str
    kind: str
    label: str
    formula: str
    unit: str = ""
    category: str = ""


@dataclass
class Variant:
    name: str
    description: str = ""
    based_on: str = ""
    inputs: dict[str, Input] = field(default_factory=dict)
    lines: dict[str, Line] = field(default_factory=dict)
    results: dict[str, Any] = field(default_factory=dict)


def _num(value: Any, what: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{what} must be a number")
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return evaluate(value)
        except CalculationError as exc:
            raise ValueError(f"{what}: {exc}") from exc
    raise ValueError(f"{what} must be a number")


class BusinessModel:
    """All variants of one entrepreneur's business, plus its change history."""

    def __init__(self) -> None:
        self.profile: dict[str, Any] = {"currency": "AED"}
        self.variants: dict[str, Variant] = {}
        self.history: list[dict[str, Any]] = []
        self.revision = 0

    # ------------------------------------------------------------------ update
    def update(self, args: dict[str, Any], validate_source: SourceValidator) -> dict[str, Any]:
        """Apply one `update_business_model` tool call and return the recalculated result."""
        variant_name = str(args.get("variant") or "baseline").strip().lower().replace(" ", "_")
        if not _IDENT.match(variant_name):
            raise ValueError(f"Invalid variant name '{variant_name}' (use lowercase letters, digits, underscores)")

        rejected: list[dict[str, str]] = []
        changes: list[str] = []

        # profile is shared by all variants
        profile_update = args.get("profile") or {}
        if not isinstance(profile_update, dict):
            raise ValueError("profile must be an object")
        for key, value in profile_update.items():
            if value in (None, ""):
                continue
            if self.profile.get(key) != value:
                changes.append(f"profile.{key} updated")
            self.profile[key] = value

        # create the variant (optionally copied from another one)
        created = False
        if variant_name not in self.variants:
            copy_from = args.get("copy_from")
            if copy_from:
                copy_from = str(copy_from).strip().lower()
                if copy_from not in self.variants:
                    raise ValueError(f"copy_from variant '{copy_from}' does not exist; existing: {list(self.variants)}")
                variant = copy.deepcopy(self.variants[copy_from])
                variant.name = variant_name
                variant.based_on = copy_from
                variant.results = {}
            else:
                variant = Variant(name=variant_name)
            self.variants[variant_name] = variant
            created = True
            changes.append(f"created variant '{variant_name}'" + (f" from '{copy_from}'" if copy_from else ""))
        variant = self.variants[variant_name]
        if args.get("variant_description"):
            variant.description = str(args["variant_description"])

        before = copy.deepcopy(variant.results) if variant.results else None
        before_inputs = {k: v.likely for k, v in variant.inputs.items()}

        # removals
        for key in args.get("remove") or []:
            key = str(key)
            if key in variant.inputs:
                del variant.inputs[key]
                changes.append(f"removed input {key}")
            elif key in variant.lines:
                del variant.lines[key]
                changes.append(f"removed line {key}")

        # inputs
        for raw in args.get("inputs") or []:
            try:
                inp = self._parse_input(raw, validate_source)
            except ValueError as exc:
                rejected.append({"item": str(raw.get("name", "?")) if isinstance(raw, dict) else "?", "reason": str(exc)})
                continue
            if inp.name in variant.lines:
                rejected.append({"item": inp.name, "reason": "name already used by a line"})
                continue
            old = variant.inputs.get(inp.name)
            if old is None:
                changes.append(f"added input {inp.name} = {_fmt(inp.likely, inp.unit)} ({inp.source})")
            elif (old.likely, old.pessimistic, old.optimistic, old.source) != (
                inp.likely, inp.pessimistic, inp.optimistic, inp.source
            ):
                changes.append(
                    f"changed {inp.name}: {_fmt(old.likely, old.unit)} -> {_fmt(inp.likely, inp.unit)} ({inp.source})"
                )
            variant.inputs[inp.name] = inp

        # lines
        for raw in args.get("lines") or []:
            try:
                line = self._parse_line(raw)
            except ValueError as exc:
                rejected.append({"item": str(raw.get("id", "?")) if isinstance(raw, dict) else "?", "reason": str(exc)})
                continue
            if line.id in variant.inputs:
                rejected.append({"item": line.id, "reason": "id already used by an input"})
                continue
            old_line = variant.lines.get(line.id)
            if old_line is None:
                changes.append(f"added {line.kind} line {line.id} = {line.formula}")
            elif asdict(old_line) != asdict(line):
                changes.append(f"changed line {line.id}: {old_line.formula} -> {line.formula}")
            variant.lines[line.id] = line

        results = self.compute(variant)
        variant.results = results
        self.revision += 1

        delta = _delta(before, results) if before else []
        input_deltas = [
            f"{k}: {tidy(before_inputs[k])} -> {tidy(v.likely)}"
            for k, v in variant.inputs.items()
            if k in before_inputs and before_inputs[k] != v.likely
        ]
        entry = {
            "revision": self.revision,
            "variant": variant_name,
            "reason": str(args.get("reason") or ""),
            "changes": changes,
            "metric_deltas": delta,
            "created": created,
        }
        if changes or delta:
            self.history.append(entry)

        out: dict[str, Any] = {
            "variant": variant_name,
            "revision": self.revision,
            "currency": self.profile.get("currency", "AED"),
            "results": results,
            "changes_applied": changes,
            "recalculated_vs_previous": delta,
            "input_value_changes": input_deltas,
        }
        if rejected:
            out["rejected"] = rejected
            out["rejected_help"] = (
                "These items were NOT applied. Fix the source/format and send only them again. "
                "Sources must be 'user', 'fact:<ID>' (an ID from lookup_facts), 'web:<URL>' (a URL returned by "
                "web_search/read_webpage this session), 'calc' (derived; explain in note) or 'assumption' "
                "(explain the basis in note and tell the entrepreneur it needs confirming)."
            )
        if variant_name != "baseline" and "baseline" in self.variants and self.variants["baseline"].results:
            out["comparison_to_baseline"] = compare(self.variants["baseline"].results, results)
        return out

    # ------------------------------------------------------------- parsing
    @staticmethod
    def _parse_input(raw: Any, validate_source: SourceValidator) -> Input:
        if not isinstance(raw, dict):
            raise ValueError("each input must be an object")
        name = str(raw.get("name", "")).strip()
        if not _IDENT.match(name):
            raise ValueError(f"invalid input name '{name}' (lowercase snake_case)")
        if "likely" not in raw:
            raise ValueError("'likely' value is required")
        likely = _num(raw["likely"], f"{name}.likely")
        pess = _num(raw.get("pessimistic", likely), f"{name}.pessimistic")
        opt = _num(raw.get("optimistic", likely), f"{name}.optimistic")
        source = str(raw.get("source", "")).strip()
        ok, kind, message = validate_source(source)
        if not ok:
            raise ValueError(message)
        note = str(raw.get("note", "")).strip()
        if kind in ("assumption", "calc") and not note:
            raise ValueError(f"source '{kind}' needs a note explaining the basis")
        return Input(
            name=name,
            label=str(raw.get("label") or name.replace("_", " ")),
            unit=str(raw.get("unit") or ""),
            likely=likely,
            pessimistic=pess,
            optimistic=opt,
            source=source,
            source_kind=kind,
            note=note,
        )

    @staticmethod
    def _parse_line(raw: Any) -> Line:
        if not isinstance(raw, dict):
            raise ValueError("each line must be an object")
        line_id = str(raw.get("id", "")).strip()
        if not _IDENT.match(line_id):
            raise ValueError(f"invalid line id '{line_id}' (lowercase snake_case)")
        kind = str(raw.get("kind", "")).strip()
        if kind not in LINE_KINDS:
            raise ValueError(f"kind must be one of {LINE_KINDS}")
        formula = str(raw.get("formula", "")).strip()
        if not formula:
            raise ValueError("formula is required")
        category = str(raw.get("category") or "").strip()
        if kind == "impact":
            if category not in IMPACT_CATEGORIES:
                raise ValueError(f"impact lines need category in {IMPACT_CATEGORIES}")
        return Line(
            id=line_id,
            kind=kind,
            label=str(raw.get("label") or line_id.replace("_", " ")),
            formula=formula,
            unit=str(raw.get("unit") or ""),
            category=category,
        )

    # ------------------------------------------------------------- compute
    def compute(self, variant: Variant) -> dict[str, Any]:
        cases: dict[str, Any] = {}
        errors: dict[str, str] = {}
        for case in CASES:
            values, errs = _evaluate_lines(variant, case)
            errors.update(errs)
            cases[case] = _summarise(variant, values)
        # environmental lines, per case
        impacts = []
        for line in variant.lines.values():
            if line.kind == "impact":
                impacts.append({
                    "id": line.id,
                    "label": line.label,
                    "category": line.category,
                    "unit": line.unit,
                    **{case: cases[case]["lines"].get(line.id) for case in CASES},
                })
        financial = {
            case: {k: v for k, v in cases[case].items() if k != "lines"} for case in CASES
        }
        result: dict[str, Any] = {
            "financials": financial,
            "lines": [
                {
                    "id": l.id, "kind": l.kind, "label": l.label, "unit": l.unit, "formula": l.formula,
                    **{case: cases[case]["lines"].get(l.id) for case in CASES},
                }
                for l in variant.lines.values() if l.kind != "impact"
            ],
            "impacts": impacts,
            "top_drivers": _drivers(variant),
            "unconfirmed_assumptions": [
                {"name": i.name, "label": i.label, "value": tidy(i.likely), "unit": i.unit, "basis": i.note}
                for i in variant.inputs.values() if i.source_kind == "assumption"
            ],
            "warnings": _warnings(variant, financial),
        }
        if errors:
            result["formula_errors"] = errors
        return result

    # --------------------------------------------------------------- export
    def to_dict(self) -> dict[str, Any]:
        return {
            "profile": self.profile,
            "revision": self.revision,
            "variants": {
                name: {
                    "name": v.name,
                    "description": v.description,
                    "based_on": v.based_on,
                    "inputs": [asdict(i) for i in v.inputs.values()],
                    "lines": [asdict(l) for l in v.lines.values()],
                    "results": v.results,
                }
                for name, v in self.variants.items()
            },
            "history": self.history,
        }


# ---------------------------------------------------------------------- helpers
def _fmt(value: float, unit: str) -> str:
    v = tidy(value)
    text = f"{v:g}" if 0 < abs(v) < 0.01 else f"{v:,.2f}".rstrip("0").rstrip(".")
    return f"{text} {unit}".strip()


def _evaluate_lines(variant: Variant, case: str, overrides: Optional[dict[str, float]] = None):
    """Evaluate every line for one case, resolving line-to-line references in dependency order."""
    scope = {name: inp.value(case) for name, inp in variant.inputs.items()}
    if overrides:
        scope.update(overrides)
    pending = dict(variant.lines)
    values: dict[str, float] = {}
    errors: dict[str, str] = {}
    progress = True
    while pending and progress:
        progress = False
        for line_id, line in list(pending.items()):
            deps = names_in(line.formula)
            unresolved = [d for d in deps if d not in scope and d in pending]
            if unresolved:
                continue
            missing = [d for d in deps if d not in scope and d not in pending]
            if missing:
                errors[line_id] = f"unknown name(s) {missing} - add them as inputs"
                del pending[line_id]
                progress = True
                continue
            try:
                values[line_id] = evaluate(line.formula, scope)
                scope[line_id] = values[line_id]
            except CalculationError as exc:
                errors[line_id] = str(exc)
            del pending[line_id]
            progress = True
    for line_id in pending:
        errors[line_id] = "circular reference between lines"
    return values, errors


def _summarise(variant: Variant, values: dict[str, float]) -> dict[str, Any]:
    def total(kind: str) -> float:
        return sum(values.get(l.id, 0.0) for l in variant.lines.values() if l.kind == kind)

    capex = total("capex")
    revenue = total("revenue")
    opex = total("opex")
    profit = revenue - opex
    payback = capex / profit if profit > 0 and capex > 0 else None
    return {
        "capex": tidy(capex),
        "annual_revenue": tidy(revenue),
        "annual_opex": tidy(opex),
        "annual_profit": tidy(profit),
        "profit_margin_pct": tidy(profit / revenue * 100) if revenue else None,
        "payback_years": tidy(payback) if payback is not None else None,
        "payback_months": round(payback * 12) if payback is not None else None,
        "payback_note": None if payback is not None else (
            "no payback: the business loses money in this case" if profit <= 0 else "no up-front investment recorded"
        ),
        "lines": {k: tidy(v) for k, v in values.items()},
    }


def _profit(variant: Variant, overrides: dict[str, float]) -> Optional[float]:
    values, errors = _evaluate_lines(variant, "likely", overrides)
    if errors:
        return None
    s = _summarise(variant, values)
    return s["annual_profit"]


def _drivers(variant: Variant, top: int = 3) -> list[dict[str, Any]]:
    """One-at-a-time sensitivity: swing in likely-case annual profit when each input moves across its range."""
    swings = []
    for name, inp in variant.inputs.items():
        if inp.pessimistic == inp.optimistic:
            continue
        low = _profit(variant, {name: inp.pessimistic})
        high = _profit(variant, {name: inp.optimistic})
        if low is None or high is None:
            continue
        swing = abs(high - low)
        if swing > 0:
            swings.append({
                "input": name,
                "label": inp.label,
                "range": [tidy(inp.pessimistic), tidy(inp.optimistic)],
                "unit": inp.unit,
                "profit_at_pessimistic": tidy(low),
                "profit_at_optimistic": tidy(high),
                "profit_swing": tidy(swing),
            })
    swings.sort(key=lambda d: d["profit_swing"], reverse=True)
    return swings[:top]


def _warnings(variant: Variant, financial: dict[str, Any]) -> list[str]:
    warnings = []
    kinds = {l.kind for l in variant.lines.values()}
    if variant.lines and "revenue" not in kinds:
        warnings.append("No revenue lines yet.")
    if variant.lines and "opex" not in kinds:
        warnings.append("No running-cost (opex) lines yet - profit is overstated.")
    if variant.lines and "capex" not in kinds:
        warnings.append("No up-front investment (capex) line - payback cannot be calculated.")
    if variant.lines and "impact" not in kinds:
        warnings.append("No environmental impact lines yet (energy, water, waste, carbon, end of life).")
    if financial["likely"]["annual_profit"] <= 0 < len(variant.lines):
        warnings.append("Likely case is loss-making - say so plainly.")
    if financial["pessimistic"]["annual_profit"] < 0 < financial["likely"]["annual_profit"]:
        warnings.append("Pessimistic case loses money - mention the downside risk.")
    for inp in variant.inputs.values():
        lo, hi = sorted((inp.pessimistic, inp.optimistic))
        if not (lo <= inp.likely <= hi):
            warnings.append(f"Input {inp.name}: likely value lies outside its pessimistic-optimistic range.")
    used = set()
    for line in variant.lines.values():
        used |= names_in(line.formula)
    unused = [n for n in variant.inputs if n not in used]
    if unused:
        warnings.append(f"Inputs not used by any line: {unused}")
    return warnings


_DELTA_KEYS = ("capex", "annual_revenue", "annual_opex", "annual_profit", "payback_years")


def _delta(before: dict[str, Any], after: dict[str, Any]) -> list[dict[str, Any]]:
    """Likely-case metric changes between two result sets (the 'what changed' for refinement)."""
    out = []
    b, a = before.get("financials", {}).get("likely", {}), after.get("financials", {}).get("likely", {})
    for key in _DELTA_KEYS:
        if b.get(key) != a.get(key):
            out.append({"metric": key, "before": b.get(key), "after": a.get(key)})
    b_imp = {i["id"]: i for i in before.get("impacts", [])}
    for imp in after.get("impacts", []):
        old = b_imp.get(imp["id"])
        if old and old.get("likely") != imp.get("likely"):
            out.append({"metric": imp["id"], "unit": imp["unit"], "before": old.get("likely"), "after": imp.get("likely")})
    return out


def compare(base: dict[str, Any], other: dict[str, Any]) -> dict[str, Any]:
    """Likely-case comparison of a variant against the baseline (used for the greener alternative)."""
    def pct(old, new):
        if old in (None, 0) or new is None:
            return None
        return tidy((new - old) / abs(old) * 100)

    fin = []
    b, o = base["financials"]["likely"], other["financials"]["likely"]
    for key in _DELTA_KEYS:
        if b.get(key) is None and o.get(key) is None:
            continue
        diff = None if b.get(key) is None or o.get(key) is None else tidy(o[key] - b[key])
        fin.append({"metric": key, "baseline": b.get(key), "variant": o.get(key), "difference": diff,
                    "change_pct": pct(b.get(key), o.get(key))})
    base_imp = {i["id"]: i for i in base.get("impacts", [])}
    imp = []
    for i in other.get("impacts", []):
        bi = base_imp.get(i["id"])
        if bi is None:
            imp.append({"id": i["id"], "label": i["label"], "unit": i["unit"], "baseline": None, "variant": i["likely"]})
            continue
        diff = None if bi["likely"] is None or i["likely"] is None else tidy(i["likely"] - bi["likely"])
        imp.append({"id": i["id"], "label": i["label"], "unit": i["unit"], "baseline": bi["likely"],
                    "variant": i["likely"], "difference": diff, "change_pct": pct(bi["likely"], i["likely"])})
    return {"financial_likely": fin, "impacts_likely": imp}
