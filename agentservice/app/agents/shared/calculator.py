"""calculate(): safe arithmetic for the LLM. The expression is parsed, never
eval'd, and anything outside the operations below is refused."""
from __future__ import annotations

import ast
import math
import operator
import statistics
from datetime import date
from typing import Any

_BINARY = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


def _ratio(name: str, part: float, whole: float) -> float:
    if whole == 0:
        raise ValueError(f"{name} needs a non-zero whole")
    return part / whole


def _date_diff(start: str, end: str | None = None) -> int:
    if not isinstance(start, str) or not isinstance(end, (str, type(None))):
        raise ValueError("date_diff(start_date[, end_date]) takes ISO date strings")
    return ((date.fromisoformat(end[:10]) if end else date.today()) - date.fromisoformat(start[:10])).days


# Take one list, or the numbers as separate arguments.
_LIST_FUNCTIONS = {
    "sum": sum, "average": statistics.fmean, "avg": statistics.fmean, "median": statistics.median,
    "min": min, "max": max, "stdev": statistics.stdev, "count": lambda v: float(len(v)),
}
_FUNCTIONS = {
    "percentage": lambda part, whole: _ratio("percentage", part, whole) * 100,
    "probability": lambda matching, total: _ratio("probability", matching, total),
    "percent_change": lambda old, new: _ratio("percent_change", new - old, old) * 100,
    "round": lambda value, digits=0: round(value, int(digits)), "abs": abs, "sqrt": math.sqrt,
    "sort_asc": lambda values: sorted(values), "sort_desc": lambda values: sorted(values, reverse=True),
    "date_diff": _date_diff,
}


def _evaluate(node: ast.AST) -> Any:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float, str)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
        left, right = _evaluate(node.left), _evaluate(node.right)
        if not all(isinstance(v, (int, float)) for v in (left, right)):
            raise ValueError("arithmetic only works on numbers")
        return _BINARY[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_evaluate(node.operand)
    if isinstance(node, ast.List):
        return [_evaluate(e) for e in node.elts]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        args = [_evaluate(a) for a in node.args]
        if node.func.id in _LIST_FUNCTIONS:
            values = args[0] if len(args) == 1 and isinstance(args[0], list) else args
            if not values and node.func.id not in ("sum", "count"):
                raise ValueError(f"{node.func.id} of an empty list")
            return _LIST_FUNCTIONS[node.func.id](values)
        if node.func.id in _FUNCTIONS:
            return _FUNCTIONS[node.func.id](*args)
        raise ValueError(f"unsupported function: {node.func.id}")
    raise ValueError(f"unsupported expression element: {ast.dump(node)}")


def calculate(expression: str) -> dict:
    try:
        return {"result": _evaluate(ast.parse(expression, mode="eval").body)}
    except Exception as exc:
        return {"error": f"could not evaluate expression: {exc}"}


SCHEMA = {"type": "function", "function": {
    "name": "calculate",
    "description": (
        "Exact arithmetic on numbers you already have: + - * /, sum, average, median, min, max, stdev, count, "
        "percentage(part, whole), probability(matching, total), percent_change(old, new), round, abs, sqrt, "
        "sort_asc, sort_desc, date_diff(start[, end]). For figures over HR records use analyze_hr_data instead."),
    "parameters": {"type": "object", "properties": {"expression": {
        "type": "string", "description": "e.g. percent_change(12, 15) or sum([3, 4.5, 2])"}}, "required": ["expression"]},
}}
