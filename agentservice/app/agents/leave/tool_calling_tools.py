"""The Leave Agent's tools: check who may see the record, then fetch it. Read-only."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

from app.agents.leave import tools as raw_tools
from app.agents.shared import access, teams
from app.agents.shared.access import Caller
from app.agents.shared.mcp_client import MCPServiceError


def _hide_reasons(records: list[dict], owner: str, caller: Caller) -> list[dict]:
    """Why someone took leave is private: only they see it."""
    if owner.strip().upper() == caller["employee_id"].strip().upper():
        return records
    return [{k: v for k, v in r.items() if k != "reason"} for r in records]


def _hide_team_reasons(result: dict, caller: Caller) -> dict:
    for entry in result.get("entries") or []:
        if entry.get("employee_no"):
            entry["leave_records"] = _hide_reasons(entry.get("leave_records") or [], entry["employee_no"], caller)
    return result


# --- One person's leave -----------------------------------------------------

async def get_leave_balance(
    *, caller: Caller, token: Optional[str], employee_no: Optional[str] = None,
    year: Optional[int] = None, **_ignored,
) -> dict:
    target, error = await access.resolve_target(caller, token, employee_no)
    if error is not None:
        return error
    try:
        return await raw_tools.get_leave_balance(target, year or date.today().year, token=token)
    except MCPServiceError:
        return {"error": "leave balance is currently unavailable"}


async def get_leave_types(
    *, caller: Caller, token: Optional[str], employee_no: Optional[str] = None,
    year: Optional[int] = None, **_ignored,
) -> dict:
    target, error = await access.resolve_target(caller, token, employee_no)
    if error is not None:
        return error
    try:
        return await raw_tools.get_leave_types(target, year or date.today().year, token=token)
    except MCPServiceError:
        return {"error": "leave types are currently unavailable"}


async def get_leave_history(
    *, caller: Caller, token: Optional[str], employee_no: Optional[str] = None, **_ignored,
) -> dict:
    target, error = await access.resolve_target(caller, token, employee_no)
    if error is not None:
        return error
    try:
        result = await raw_tools.get_leave_history(target, token=token)
    except MCPServiceError:
        return {"error": "leave history is currently unavailable"}
    if result.get("history") is not None:
        result["history"] = _hide_reasons(result["history"], target, caller)
    return result


async def get_leave_calendar(
    *, caller: Caller, token: Optional[str], start_date: str, end_date: str,
    employee_no: Optional[str] = None, **_ignored,
) -> dict:
    target, error = await access.resolve_target(caller, token, employee_no)
    if error is not None:
        return error
    unavailable = {"error": "leave calendar is currently unavailable"}
    try:
        found = await raw_tools.get_team_leave_calendar([target], start_date, end_date, token=token)
    except MCPServiceError:
        return unavailable
    if found.get("category") != "SUCCESS":
        return unavailable
    entry = next((e for e in found.get("entries", []) if e.get("employee_no") == target), {})
    return {"category": "SUCCESS", "employee_no": target,
            "records": _hide_reasons(entry.get("leave_records", []), target, caller)}


async def get_leave_request_status(*, caller: Caller, token: Optional[str], request_id: int, **_ignored) -> dict:
    """The caller's own request, or one from someone they are allowed to see."""
    not_found = {"error": "no leave request found with that ID"}
    try:
        found = await raw_tools.get_leave_request_status(request_id, token=token)
    except MCPServiceError:
        return {"error": "leave request status is currently unavailable"}
    if found.get("category") != "SUCCESS":
        return not_found
    _, error = await access.resolve_target(caller, token, found.get("request", {}).get("employee_no"))
    return found if error is None else not_found


async def get_holiday_calendar(
    *, caller: Caller, token: Optional[str], start_date: str, end_date: str,
    location: Optional[str] = None, **_ignored,
) -> dict:
    try:
        return await raw_tools.get_holiday_calendar(start_date, end_date, location, token=token)
    except MCPServiceError:
        return {"error": "holiday calendar is currently unavailable"}


# --- Teams and departments --------------------------------------------------

def _next_30_days(start_date: Optional[str], end_date: Optional[str]) -> tuple[str, str]:
    """The period to show if the question didn't name one."""
    today = date.today()
    return start_date or today.isoformat(), end_date or (today + timedelta(days=30)).isoformat()


async def get_team_leave_calendar(
    *, caller: Caller, token: Optional[str],
    start_date: Optional[str] = None, end_date: Optional[str] = None, **_ignored,
) -> dict:
    period = _next_30_days(start_date, end_date)
    return _hide_team_reasons(await teams.for_own_team(
        caller, lambda ids: raw_tools.get_team_leave_calendar(ids, *period, token=token),
        what="team leave calendar"), caller)


async def get_department_leave_calendar(
    *, caller: Caller, token: Optional[str], department: Optional[str] = None,
    start_date: Optional[str] = None, end_date: Optional[str] = None, **_ignored,
) -> dict:
    period = _next_30_days(start_date, end_date)
    return _hide_team_reasons(await teams.for_department(
        caller, department, lambda ids: raw_tools.get_team_leave_calendar(ids, *period, token=token),
        what="department leave calendar", when_empty={}), caller)


async def get_pending_team_leave_requests(*, caller: Caller, token: Optional[str], **_ignored) -> dict:
    return await teams.pending_requests(
        caller, lambda ids: raw_tools.get_pending_team_leave_requests(ids, token=token), what="pending leave requests")


def get_current_date() -> dict:
    return {"today": date.today().isoformat()}
