"""The attendance lookups on mcpservice, one function each. No permission checks here:
tool_calling_tools.py makes those first."""
from typing import Optional

from app.agents.shared.mcp_client import call as _call


async def get_daily_attendance(employee_no: str, date: str, token: Optional[str] = None) -> dict:
    return await _call("get_daily_attendance", {"employee_no": employee_no, "date": date})


async def get_monthly_attendance(employee_no: str, month: str, token: Optional[str] = None) -> dict:
    return await _call("get_monthly_attendance", {"employee_no": employee_no, "month": month})


async def get_team_attendance(employee_nos: list[str], date: str, token: Optional[str] = None) -> dict:
    return await _call("get_team_attendance", {"employee_nos": employee_nos, "date": date})


async def get_team_attendance_summary(
    employee_nos: list[str], start_date: str, end_date: str, token: Optional[str] = None,
) -> dict:
    return await _call(
        "get_team_attendance_summary", {"employee_nos": employee_nos, "start_date": start_date, "end_date": end_date},
    )


async def get_pending_team_regularization_requests(employee_nos: Optional[list[str]], token: Optional[str] = None) -> dict:
    return await _call("get_pending_team_regularization_requests", {"employee_nos": employee_nos})


async def get_attendance_status(employee_no: str, date: str, token: Optional[str] = None) -> dict:
    return await _call("get_attendance_status", {"employee_no": employee_no, "date": date})


async def get_swipe_details(employee_no: str, date: str, token: Optional[str] = None) -> dict:
    return await _call("get_swipe_details", {"employee_no": employee_no, "date": date})


async def get_attendance_history(employee_no: str, start_date: str, end_date: str, token: Optional[str] = None) -> dict:
    return await _call("get_attendance_history", {"employee_no": employee_no, "start_date": start_date, "end_date": end_date})


async def get_working_hours(employee_no: str, start_date: str, end_date: str, token: Optional[str] = None) -> dict:
    return await _call("get_working_hours", {"employee_no": employee_no, "start_date": start_date, "end_date": end_date})


async def get_attendance_summary(employee_no: str, start_date: str, end_date: str, token: Optional[str] = None) -> dict:
    return await _call("get_attendance_summary", {"employee_no": employee_no, "start_date": start_date, "end_date": end_date})


async def get_attendance_exceptions(employee_no: str, start_date: str, end_date: str, token: Optional[str] = None) -> dict:
    return await _call("get_attendance_exceptions", {"employee_no": employee_no, "start_date": start_date, "end_date": end_date})


async def get_shift_details(employee_no: str, date: str, token: Optional[str] = None) -> dict:
    return await _call("get_shift_details", {"employee_no": employee_no, "date": date})


async def get_regularization_status(request_id: int, token: Optional[str] = None) -> dict:
    return await _call("get_regularization_status", {"request_id": request_id})


async def get_regularization_request(request_id: int, token: Optional[str] = None) -> dict:
    return await _call("get_regularization_request", {"request_id": request_id})


async def validate_regularization_request(
    employee_no: str, date: str, check_in: str, check_out: str, reason: str, token: Optional[str] = None,
) -> dict:
    return await _call("validate_regularization_request", {
        "employee_no": employee_no, "date": date, "check_in": check_in, "check_out": check_out, "reason": reason,
    })


async def submit_regularization_request(
    employee_no: str, date: str, check_in: str, check_out: str, reason: str,
    confirmation_token: str, token: Optional[str] = None,
) -> dict:
    return await _call("submit_regularization_request", {
        "employee_no": employee_no, "date": date, "check_in": check_in, "check_out": check_out,
        "reason": reason, "confirmation_token": confirmation_token,
    })


async def withdraw_regularization_request(employee_no: str, request_id: int, token: Optional[str] = None) -> dict:
    return await _call("withdraw_regularization_request", {"employee_no": employee_no, "request_id": request_id})


async def approve_regularization_request(approver_employee_no: str, request_id: int, token: Optional[str] = None) -> dict:
    return await _call("approve_regularization_request", {"approver_employee_no": approver_employee_no, "request_id": request_id})


async def reject_regularization_request(approver_employee_no: str, request_id: int, token: Optional[str] = None) -> dict:
    return await _call("reject_regularization_request", {"approver_employee_no": approver_employee_no, "request_id": request_id})
