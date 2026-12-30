"""Lookups for a whole team or department, shared by the Leave and Attendance tools."""
from __future__ import annotations

import asyncio
from typing import Any, Awaitable, Callable, Optional

from app.agents.shared import access, mcp_client
from app.agents.shared.access import Caller
from app.agents.shared.mcp_client import MCPServiceError

DEPARTMENT_TIMEOUT_SECONDS = 30.0  # for each of the two lookups


def _ids(people: list[dict]) -> list[str]:
    return [p["employee_id"] for p in people if p.get("employee_id")]


async def for_own_team(
    caller: Caller, lookup: Callable[[list[str]], Awaitable[dict]], *, what: str, rows: str = "entries",
) -> dict:
    """`lookup` for everyone below the caller. Always the caller's own team, never a manager the LLM names."""
    try:
        directory = await mcp_client.call("get_team_directory", {"manager_no": caller["employee_id"]})
        team = directory.get("entries", [])
        result = await lookup(_ids(team))
    except MCPServiceError:
        return {"error": f"{what} is currently unavailable"}
    access.attach_names(result.get(rows), team)
    return result


async def for_department(
    caller: Caller, department: Optional[str], lookup: Callable[[list[str]], Awaitable[dict]], *,
    what: str, when_empty: dict[str, Any],
) -> dict:
    """`lookup` for a department, or for the whole company if none is named. HR and executives only."""
    department, allowed = access.resolve_department_scope(caller.get("role"), department)
    if not allowed:
        return {"error": "not authorized to query by department name -- ask about your own team instead"}
    try:
        directory = await asyncio.wait_for(
            mcp_client.call("get_team_directory", {"department": department}), DEPARTMENT_TIMEOUT_SECONDS)
    except (MCPServiceError, asyncio.TimeoutError):
        return {"error": "department roster is currently unavailable -- please try again shortly"}

    roster = directory.get("entries", [])
    ids = _ids(roster)
    # Both counts are reported, so an answer never passes off part of a department as all of it.
    scope = {"department": department, "covered_count": len(ids), "total_count": directory.get("total_count", len(roster))}
    if not ids:
        return {"category": "SUCCESS", "entries": [], **when_empty, **scope}
    try:
        result = await asyncio.wait_for(lookup(ids), DEPARTMENT_TIMEOUT_SECONDS)
    except (MCPServiceError, asyncio.TimeoutError):
        return {"error": f"{what} is currently unavailable -- please try again shortly"}
    access.attach_names(result.get("entries"), roster)
    return {**result, **scope}


async def pending_requests(
    caller: Caller, lookup: Callable[[Optional[list[str]]], Awaitable[dict]], *, what: str,
) -> dict:
    """Pending requests the caller can decide on: everyone's for HR and executives, else their direct reports'."""
    try:
        if caller.get("role") in access.ORG_WIDE_ROLES:
            return await lookup(None)
        hierarchy = await mcp_client.call("get_reporting_hierarchy", {"employee_no": caller["employee_id"]})
        reports = hierarchy.get("direct_reports", [])
        result = await lookup(_ids(reports))
    except MCPServiceError:
        return {"error": f"{what} are currently unavailable"}
    access.attach_names(result.get("requests"), reports)
    return result
