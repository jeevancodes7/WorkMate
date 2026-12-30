"""Centralized employee-identity resolution for the orchestrator."""
from __future__ import annotations

import asyncio
import re
from typing import Literal, Optional, TypedDict

from app.config import IDENTITY_RESOLUTION_TIMEOUT_SECONDS

# Letters followed by digits, no fixed prefix -- matches every employee-ID shape already seen live and in this
# codebase's own test fixtures.
_EMPLOYEE_ID_SHAPE_RE = re.compile(r"^[A-Za-z]+[0-9]+$")


def _looks_like_employee_id(hint: str) -> bool:
    return bool(_EMPLOYEE_ID_SHAPE_RE.match(hint.strip()))


class NameResolutionResult(TypedDict):
    status: Literal["resolved", "ambiguous", "not_found", "unavailable"]
    employee_no: Optional[str]
    matches: Optional[list[dict]]


async def resolve_employee_name(name: str, *, caller: dict, token: Optional[str]) -> NameResolutionResult:
    """Single-hint resolution. Skips the search entirely (treated as already resolved) when `name` itself looks
    like a literal employee-ID token -- see _looks_like_employee_id."""
    if _looks_like_employee_id(name):
        return {"status": "resolved", "employee_no": name.strip().upper(), "matches": None}

    from app.agents.employee.tool_calling_tools import search_employees

    try:
        result = await asyncio.wait_for(
            search_employees(caller=caller, token=token, name=name),
            timeout=IDENTITY_RESOLUTION_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        return {"status": "unavailable", "employee_no": None, "matches": None}

    if "error" in result:
        return {"status": "unavailable", "employee_no": None, "matches": None}

    rows = result.get("results", [])
    if len(rows) == 0:
        return {"status": "not_found", "employee_no": None, "matches": None}
    if len(rows) > 1:
        return {"status": "ambiguous", "employee_no": None, "matches": rows}
    return {"status": "resolved", "employee_no": rows[0].get("employee_id"), "matches": None}


async def resolve_names_batch(names: set[str], *, caller: dict, token: Optional[str]) -> dict[str, NameResolutionResult]:
    """Resolves every DISTINCT name across the whole turn concurrently -- exactly once per distinct name, even
    when 2+ domains need the same person this turn (the "resolve Kavin D once, use it for leave AND attendance"
    requirement)."""
    distinct = sorted(names)
    if not distinct:
        return {}
    results = await asyncio.gather(*(resolve_employee_name(n, caller=caller, token=token) for n in distinct))
    return dict(zip(distinct, results))


def annotate_request_with_resolved_employee(request_text: str, resolved_employee_no: Optional[str]) -> str:
    """Appends a short, explicit note naming the resolved employee_no for the specific named person
    `request_text` is about -- lets Leave/ Attendance's own existing tool-calling LLM supply employee_no
    directly to its existing GET tools."""
    if not resolved_employee_no:
        return request_text
    return f"{request_text} [resolved employee_no for the named person above: {resolved_employee_no}]"


def ambiguous_name_message(name: str, matches: list[dict]) -> str:
    listed = ", ".join(
        f"{m.get('name')} ({m.get('employee_id')}" + (f", {m['department']})" if m.get("department") else ")")
        for m in matches[:5]
    )
    return (
        f"I found multiple employees matching \"{name}\": {listed}. "
        "Please specify which one you mean, e.g. by employee ID."
    )


def not_found_or_unavailable_message(name: str, status: Literal["not_found", "unavailable"]) -> str:
    if status == "unavailable":
        return "Employee search is currently unavailable -- please try again shortly."
    return (
        f"I couldn't find an employee named \"{name}\". "
        "Please check the spelling or provide their employee ID."
    )
