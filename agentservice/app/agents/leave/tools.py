"""The leave lookups on mcpservice, one function each. No permission checks here:
tool_calling_tools.py makes those first."""
from typing import Optional

from app.agents.shared.mcp_client import call as _call


async def get_leave_balance(employee_no: str, year: int, token: Optional[str] = None) -> dict:
    return await _call("get_leave_balance", {"employee_no": employee_no, "year": year})


async def get_leave_history(employee_no: str, token: Optional[str] = None) -> dict:
    return await _call("get_leave_history", {"employee_no": employee_no})


async def get_team_leave_calendar(
    employee_nos: list[str], start_date: str, end_date: str, token: Optional[str] = None,
) -> dict:
    return await _call(
        "get_team_leave_calendar", {"employee_nos": employee_nos, "start_date": start_date, "end_date": end_date},
    )


async def get_pending_team_leave_requests(employee_nos: Optional[list[str]], token: Optional[str] = None) -> dict:
    return await _call("get_pending_team_leave_requests", {"employee_nos": employee_nos})


async def get_leave_request_status(request_id: int, token: Optional[str] = None) -> dict:
    return await _call("get_leave_request_status", {"request_id": request_id})


async def get_leave_types(employee_no: str, year: int, token: Optional[str] = None) -> dict:
    return await _call("get_leave_types", {"employee_no": employee_no, "year": year})


async def get_leave_calendar(employee_no: str, start_date: str, end_date: str, token: Optional[str] = None) -> dict:
    return await _call("get_leave_calendar", {"employee_no": employee_no, "start_date": start_date, "end_date": end_date})


async def get_holiday_calendar(
    start_date: str, end_date: str, location: Optional[str] = None, token: Optional[str] = None,
) -> dict:
    return await _call("get_holiday_calendar", {"start_date": start_date, "end_date": end_date, "location": location})
