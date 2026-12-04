"""Safe arithmetic evaluator.

The language model never does maths in its head: every number it says is
computed here (or by the business-model engine, which uses this evaluator).
Only arithmetic is allowed - no attribute access, no imports, no loops - so a
model-written expression cannot run arbitrary code.
"""

from __future__ import annotations

import ast
import math
import operator
import re
from typing import Mapping

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}

FUNCTIONS = {
    "min": min,
    "max": max,
    "abs": abs,
    "round": round,
    "sqrt": math.sqrt,
    "ceil": math.ceil,
    "floor": math.floor,
    "log": math.log,
    "log10": math.log10,
    "exp": math.exp,
    "sum": lambda *xs: sum(xs[0]) if len(xs) == 1 and isinstance(xs[0], (list, tuple)) else sum(xs),
}

_MAX_EXPONENT = 100
_MAX_MAGNITUDE = 1e18


class CalculationError(ValueError):
    """Raised for an expression that is invalid or unsafe."""


def normalise(expression: str) -> str:
    """Accept the shapes people (and models) actually type.

    - ``1,250,000`` -> ``1250000`` (thousands separators)
    - ``20%``       -> ``(20/100)``
    - ``2^3``       -> ``2**3``
    - ``×`` / ``÷`` -> ``*`` / ``/``
    """
    expr = expression.strip()
    expr = expr.replace("×", "*").replace("÷", "/").replace("−", "-")
    expr = expr.replace("^", "**")
    # thousands separators: a comma between digit groups of exactly three
    expr = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", expr)
    expr = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"(\1/100)", expr)
    return expr


def _eval(node: ast.AST, variables: Mapping[str, float]) -> float:
    if isinstance(node, ast.Expression):
        return _eval(node.body, variables)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise CalculationError(f"Only numbers are allowed, got {node.value!r}")
        return node.value
    if isinstance(node, ast.Name):
        if node.id in variables:
            return variables[node.id]
        if node.id in ("pi", "e"):
            return getattr(math, node.id)
        raise CalculationError(f"Unknown name '{node.id}'")
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left = _eval(node.left, variables)
        right = _eval(node.right, variables)
        if isinstance(node.op, ast.Pow) and abs(right) > _MAX_EXPONENT:
            raise CalculationError("Exponent too large")
        try:
            result = _BIN_OPS[type(node.op)](left, right)
        except ZeroDivisionError as exc:
            raise CalculationError("Division by zero") from exc
        if isinstance(result, complex):
            raise CalculationError("Result is not a real number")
        if abs(result) > _MAX_MAGNITUDE:
            raise CalculationError("Result is implausibly large - check the units")
        return result
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval(node.operand, variables))
    if isinstance(node, (ast.Tuple, ast.List)):
        return [_eval(elt, variables) for elt in node.elts]  # type: ignore[return-value]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FUNCTIONS:
        if node.keywords:
            raise CalculationError("Keyword arguments are not supported")
        args = [_eval(arg, variables) for arg in node.args]
        try:
            return FUNCTIONS[node.func.id](*args)
        except (TypeError, ValueError) as exc:
            raise CalculationError(f"{node.func.id}(): {exc}") from exc
    raise CalculationError(f"Unsupported syntax: {ast.dump(node)[:60]}")


def names_in(expression: str) -> set[str]:
    """Variable names an expression refers to (function names excluded)."""
    try:
        tree = ast.parse(normalise(expression), mode="eval")
    except SyntaxError:
        return set()
    funcs = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    return {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} - funcs - {"pi", "e"}


def evaluate(expression: str, variables: Mapping[str, float] | None = None) -> float:
    """Evaluate an arithmetic expression safely and return a float."""
    if not expression or not expression.strip():
        raise CalculationError("Empty expression")
    if len(expression) > 2000:
        raise CalculationError("Expression too long")
    try:
        tree = ast.parse(normalise(expression), mode="eval")
    except SyntaxError as exc:
        raise CalculationError(f"Could not parse expression: {exc.msg}") from exc
    result = _eval(tree, variables or {})
    if isinstance(result, list):
        raise CalculationError("Expression must produce a single number")
    if isinstance(result, float) and (math.isnan(result) or math.isinf(result)):
        raise CalculationError("Result is not a finite number")
    return float(result)


def tidy(value: float) -> float:
    """Round for display without losing meaning (2 dp, or 4 significant figures for tiny values)."""
    if value == 0:
        return 0.0
    if abs(value) >= 1:
        return round(value, 2)
    return float(f"{value:.4g}")
