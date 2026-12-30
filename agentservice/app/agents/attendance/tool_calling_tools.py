"""The Attendance Agent's tools: check who may see the record, then fetch it."""
from __future__ import annotations

from datetime import date as calendar_date
from typing import Any, Awaitable, Callable, Iterable, Optional

from app.agents.attendance import tools as raw_tools
from app.agents.shared import access, teams
from app.agents.shared.access import Caller
from app.agents.shared.mcp_client import MCPServiceError

# --- What each result may contain -------------------------------------------
# Only these fields reach the LLM, so a new field in the HR system is never shown by accident.

_RECORD = ("date", "status", "check_in", "check_out", "work_hours")
_TEAM_ENTRY = ("employee_no", "status", "error", "name")


def _pick(record: Optional[dict], fields: Iterable[str]) -> dict:
    return {f: (record or {}).get(f) for f in fields}


def _picks(records: Optional[list[dict]], fields: Iterable[str]) -> list[dict]:
    return [_pick(r, fields) for r in records or []]


def _only(*fields: str, **shaped: Callable[[dict], Any]) -> Callable[[dict], dict]:
    """Keeps `fields` as they are and builds the `shaped` ones. A failed lookup passes through unchanged."""
    def view(result: dict) -> dict:
        if result.get("category") != "SUCCESS":
            return result
        return {**_pick(result, ("category", *fields)), **{name: shape(result) for name, shape in shaped.items()}}
    return view


def _records(result: dict) -> list[dict]:
    return _picks(result.get("records"), _RECORD)


def _team_entries(result: dict) -> list[dict]:
    return _picks(result.get("entries"), _TEAM_ENTRY)


def _team_member(e: dict) -> dict:
    return {**_pick(e, ("employee_no", "name", "records_found", "expected_days", "average_working_hours")),
            "status_counts": dict(e.get("status_counts") or {}), "shifts": list(e.get("shifts") or [])}


_daily_view = _only(record=lambda r: _pick(r["record"], _RECORD) if r.get("record") is not None else None)
_status_view = _only("date", "status")
_swipe_view = _only("date", "check_in", "check_out")
_history_view = _only(records=_records)
_hours_view = _only("total_working_hours", daily=lambda r: _picks(r.get("daily"), ("date", "working_hours")))
_exceptions_view = _only(exceptions=lambda r: _picks(r.get("exceptions"), ("date", "details")))
_shift_view = _only("date", shift=lambda r: _pick(r.get("shift"), ("shift_name", "start_time", "end_time")))
_month_view = _only(
    summary=lambda r: _pick(r.get("summary"), ("present_days", "absent_days", "upcoming_days", "missing_punches")),
    records=_records)
_summary_view = _only(
    "start_date", "end_date", status=lambda r: _picks(r.get("status"), ("code", "label", "days")),
    days=lambda r: dict(r.get("days") or {}), averages=lambda r: dict(r.get("averages") or {}))
_team_view = _only("date", "summary", entries=_team_entries)
_department_view = _only("date", "department", "summary", "covered_count", "total_count", entries=_team_entries)
_team_summary_view = _only(
    "start_date", "end_date", "authorized_team_size", "employees_with_records", "average_working_hours",
    "average_working_hours_basis_days", "days_without_shift_data", "note",
    employees_missing_records=lambda r: list(r.get("employees_missing_records") or []),
    status_totals=lambda r: dict(r.get("status_totals") or {}),
    shift_counts=lambda r: [dict(s) for s in r.get("shift_counts") or []],
    employees=lambda r: [_team_member(e) for e in r.get("employees") or []])


# --- One person's attendance ------------------------------------------------

async def _one_person(
    caller: Caller, token: Optional[str], employee_no: Optional[str],
    lookup: Callable[..., Awaitable[dict]], *when: str, view: Callable[[dict], dict], unavailable: str,
) -> dict:
    """The caller's own record, or that of someone they are allowed to see."""
    target, error = await access.resolve_target(caller, token, employee_no)
    if error is not None:
        return error
    try:
        return view(await lookup(target, *when, token=token))
    except MCPServiceError:
        return {"error": f"{unavailable} currently unavailable"}


async def get_daily_attendance(
    *, caller: Caller, token: Optional[str], date: str, employee_no: Optional[str] = None, **_ignored,
) -> dict:
    return await _one_person(caller, token, employee_no, raw_tools.get_daily_attendance, date,
                             view=_daily_view, unavailable="attendance record is")


async def get_attendance_status(
    *, caller: Caller, token: Optional[str], date: str, employee_no: Optional[str] = None, **_ignored,
) -> dict:
    return await _one_person(caller, token, employee_no, raw_tools.get_attendance_status, date,
                             view=_status_view, unavailable="attendance status is")


async def get_swipe_details(
    *, caller: Caller, token: Optional[str], date: str, employee_no: Optional[str] = None, **_ignored,
) -> dict:
    return await _one_person(caller, token, employee_no, raw_tools.get_swipe_details, date,
                             view=_swipe_view, unavailable="swipe details are")


async def get_shift_details(
    *, caller: Caller, token: Optional[str], date: str, employee_no: Optional[str] = None, **_ignored,
) -> dict:
    return await _one_person(caller, token, employee_no, raw_tools.get_shift_details, date,
                             view=_shift_view, unavailable="shift details are")


async def get_monthly_attendance(
    *, caller: Caller, token: Optional[str], month: str, employee_no: Optional[str] = None, **_ignored,
) -> dict:
    return await _one_person(caller, token, employee_no, raw_tools.get_monthly_attendance, month,
                             view=_month_view, unavailable="attendance summary is")


async def get_attendance_history(
    *, caller: Caller, token: Optional[str], start_date: str, end_date: str,
    employee_no: Optional[str] = None, **_ignored,
) -> dict:
    return await _one_person(caller, token, employee_no, raw_tools.get_attendance_history, start_date, end_date,
                             view=_history_view, unavailable="attendance history is")


async def get_working_hours(
    *, caller: Caller, token: Optional[str], start_date: str, end_date: str,
    employee_no: Optional[str] = None, **_ignored,
) -> dict:
    return await _one_person(caller, token, employee_no, raw_tools.get_working_hours, start_date, end_date,
                             view=_hours_view, unavailable="working hours are")


async def get_attendance_exceptions(
    *, caller: Caller, token: Optional[str], start_date: str, end_date: str,
    employee_no: Optional[str] = None, **_ignored,
) -> dict:
    return await _one_person(caller, token, employee_no, raw_tools.get_attendance_exceptions, start_date, end_date,
                             view=_exceptions_view, unavailable="attendance exceptions are")


async def get_attendance_summary(
    *, caller: Caller, token: Optional[str], start_date: str, end_date: str,
    employee_no: Optional[str] = None, **_ignored,
) -> dict:
    return await _one_person(caller, token, employee_no, raw_tools.get_attendance_summary, start_date, end_date,
                             view=_summary_view, unavailable="attendance summary is")


# --- Teams and departments --------------------------------------------------

async def get_team_attendance(*, caller: Caller, token: Optional[str], date: str, **_ignored) -> dict:
    return _team_view(await teams.for_own_team(
        caller, lambda ids: raw_tools.get_team_attendance(ids, date, token=token), what="team attendance"))


async def get_team_attendance_summary(
    *, caller: Caller, token: Optional[str], start_date: str, end_date: str, **_ignored,
) -> dict:
    return _team_summary_view(await teams.for_own_team(
        caller, lambda ids: raw_tools.get_team_attendance_summary(ids, start_date, end_date, token=token),
        what="team attendance summary", rows="employees"))


async def get_department_attendance_summary(
    *, caller: Caller, token: Optional[str], date: str, department: Optional[str] = None, **_ignored,
) -> dict:
    return _department_view(await teams.for_department(
        caller, department, lambda ids: raw_tools.get_team_attendance(ids, date, token=token),
        what="department attendance summary", when_empty={"date": date, "summary": {}}))


# --- Regularization requests ------------------------------------------------

_NO_SUCH_REQUEST = {"error": "no regularization request found with that ID"}


async def get_pending_team_regularization_requests(*, caller: Caller, token: Optional[str], **_ignored) -> dict:
    return await teams.pending_requests(
        caller, lambda ids: raw_tools.get_pending_team_regularization_requests(ids, token=token),
        what="pending regularization requests")


async def get_regularization_status(*, caller: Caller, token: Optional[str], request_id: int, **_ignored) -> dict:
    """The caller's own request, or one from someone they are allowed to see."""
    try:
        found = await raw_tools.get_regularization_status(request_id, token=token)
    except MCPServiceError:
        return {"error": "regularization status is currently unavailable"}
    if found.get("category") != "SUCCESS":
        return _NO_SUCH_REQUEST
    _, error = await access.resolve_target(caller, token, found.get("request", {}).get("employee_no"))
    return found if error is None else _NO_SUCH_REQUEST


async def validate_regularization_request(
    *, caller: Caller, token: Optional[str], date: str, check_in: str, check_out: str, reason: str, **_ignored,
) -> dict:
    try:
        return await raw_tools.validate_regularization_request(
            caller["employee_id"], date, check_in, check_out, reason, token=token)
    except MCPServiceError:
        return {"error": "regularization validation is currently unavailable"}


async def submit_regularization_request(
    *, caller: Caller, token: Optional[str], date: str, check_in: str, check_out: str,
    reason: str, confirmation_token: str, **_ignored,
) -> dict:
    try:
        return await raw_tools.submit_regularization_request(
            caller["employee_id"], date, check_in, check_out, reason, confirmation_token, token=token)
    except MCPServiceError:
        return {"error": "regularization submission is currently unavailable"}


async def withdraw_regularization_request(*, caller: Caller, token: Optional[str], request_id: int, **_ignored) -> dict:
    try:
        return await raw_tools.withdraw_regularization_request(caller["employee_id"], request_id, token=token)
    except MCPServiceError:
        return {"error": "withdrawing this request is currently unavailable"}


async def _why_not_decide(request_id: int, caller: Caller, token: Optional[str]) -> Optional[dict]:
    """The reason the caller can't approve or reject this request, or None if they can."""
    try:
        found = await raw_tools.get_regularization_request(request_id, token=token)
    except MCPServiceError:
        return {"error": "unable to look up that regularization request right now"}
    if found.get("category") != "SUCCESS":
        return _NO_SUCH_REQUEST
    owner = found["request"]["employee_no"]
    if owner == caller["employee_id"]:
        return {"error": "you cannot approve or reject your own regularization request"}
    if found["request"]["status"] != "PENDING":
        return {"error": "this request is not pending -- it may already have been decided"}
    if caller.get("role") in access.ORG_WIDE_ROLES:
        return None
    _, error = await access.resolve_target(caller, token, owner)
    return None if error is None else _NO_SUCH_REQUEST


async def approve_regularization_request(*, caller: Caller, token: Optional[str], request_id: int, **_ignored) -> dict:
    refusal = await _why_not_decide(request_id, caller, token)
    if refusal is not None:
        return refusal
    try:
        return await raw_tools.approve_regularization_request(caller["employee_id"], request_id, token=token)
    except MCPServiceError:
        return {"error": "approving this request is currently unavailable"}


async def reject_regularization_request(*, caller: Caller, token: Optional[str], request_id: int, **_ignored) -> dict:
    refusal = await _why_not_decide(request_id, caller, token)
    if refusal is not None:
        return refusal
    try:
        return await raw_tools.reject_regularization_request(caller["employee_id"], request_id, token=token)
    except MCPServiceError:
        return {"error": "rejecting this request is currently unavailable"}


def get_current_date() -> dict:
    return {"today": calendar_date.today().isoformat()}
