"""services/attendance_service/service.py -- Attendance Service, its own top-level package, mirroring
services/leave_service/'s own layout and import convention exactly -- see that package's service.py docstring."""
import hashlib
from datetime import date as date_cls, datetime, time as time_cls
from typing import Any, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from services.attendance_service import repository as attendance_repository


def _compute_confirmation_token(employee_no: str, attendance_date: str, check_in: str, check_out: str) -> str:
    raw = f"{employee_no}|{attendance_date}|{check_in}|{check_out}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _parse_time(value: str) -> Optional[time_cls]:
    try:
        return datetime.strptime(value, "%H:%M").time()
    except ValueError:
        return None


async def get_daily(session: AsyncSession, employee_no: str, attendance_date: str) -> dict[str, Any]:
    record = await attendance_repository.get_daily(session, employee_no, attendance_date)
    if record is None:
        return {"category": "NOT_FOUND", "reason": f"no attendance record for {attendance_date}"}
    return {"category": "SUCCESS", "record": record}


async def get_status(session: AsyncSession, employee_no: str, attendance_date: str) -> dict[str, Any]:
    """Spec §16's get_attendance_status -- deliberately narrower than
    get_daily/get_attendance_details: just the status field, for a quick
    "am I present today" question, not the full punch/hours record."""
    record = await attendance_repository.get_daily(session, employee_no, attendance_date)
    if record is None:
        return {"category": "NOT_FOUND", "reason": f"no attendance record for {attendance_date}"}
    return {"category": "SUCCESS", "date": attendance_date, "status": record["status"]}


async def get_swipe_details(session: AsyncSession, employee_no: str, attendance_date: str) -> dict[str, Any]:
    """Spec §16's get_swipe_details -- just the punch times, for "what time
    did I check in" without the rest of get_attendance_details' payload."""
    record = await attendance_repository.get_daily(session, employee_no, attendance_date)
    if record is None:
        return {"category": "NOT_FOUND", "reason": f"no attendance record for {attendance_date}"}
    return {
        "category": "SUCCESS", "date": attendance_date,
        "check_in": record.get("check_in"), "check_out": record.get("check_out"),
    }


async def get_history(session: AsyncSession, employee_no: str, start_date: str, end_date: str) -> dict[str, Any]:
    """Spec §16's get_attendance_history -- a general date-range query,
    distinct from get_monthly_summary's whole-calendar-month convenience
    (which also computes the present/absent/late/missing_punches rollup)."""
    return {
        "category": "SUCCESS",
        "records": await attendance_repository.get_range(session, employee_no, start_date, end_date),
    }


_MIN_EXPECTED_WORKING_HOURS = 4.0


async def get_working_hours(session: AsyncSession, employee_no: str, start_date: str, end_date: str) -> dict[str, Any]:
    records = await attendance_repository.get_range(session, employee_no, start_date, end_date)
    daily = [
        {"date": r["attendance_date"], "working_hours": r.get("working_hours")}
        for r in records if r.get("working_hours") is not None
    ]
    total = sum(d["working_hours"] for d in daily)
    return {"category": "SUCCESS", "daily": daily, "total_working_hours": round(total, 2)}


def _classify_exceptions(record: dict) -> list[str]:
    exceptions = []
    if record["status"] == "absent":
        exceptions.append("absent")
    if record["status"] == "present":
        if not record.get("check_in"):
            exceptions.append("missing_check_in")
        if not record.get("check_out"):
            exceptions.append("missing_check_out")
        if not record.get("check_in") and not record.get("check_out"):
            exceptions.append("incomplete_attendance")
        elif record.get("working_hours") is not None and record["working_hours"] < _MIN_EXPECTED_WORKING_HOURS:
            exceptions.append("minimum_hours_exception")
    return exceptions


async def get_exceptions(session: AsyncSession, employee_no: str, start_date: str, end_date: str) -> dict[str, Any]:
    """Spec §12.B / §16's get_attendance_exceptions -- the whole "Attendance Exceptions" functional category
    depends on this: identifying anomalies."""
    records = await attendance_repository.get_range(session, employee_no, start_date, end_date)
    flagged = []
    for record in records:
        exception_types = _classify_exceptions(record)
        if exception_types:
            flagged.append({**record, "exception_types": exception_types})
    return {"category": "SUCCESS", "exceptions": flagged}


# Phase 1 simplification, explicitly documented: no per-employee shift assignment is modeled in this mock HRMS
# -- every employee is on the one general shift.
_DEFAULT_SHIFT = {"shift_name": "General Shift", "start_time": "09:30", "end_time": "18:30"}


async def get_shift_details(session: AsyncSession, employee_no: str, attendance_date: str) -> dict[str, Any]:
    return {"category": "SUCCESS", "date": attendance_date, "shift": _DEFAULT_SHIFT}


async def get_monthly_summary(session: AsyncSession, employee_no: str, month: str) -> dict[str, Any]:
    month_date = f"{month}-01"
    records = await attendance_repository.get_monthly(session, employee_no, month_date)
    present_days = sum(1 for r in records if r["status"] == "present")
    absent_days = sum(1 for r in records if r["status"] == "absent")
    late_marks = sum(1 for r in records if r.get("check_in") and r["check_in"] > "09:30:00")
    missing_punches = sum(1 for r in records if r["status"] == "present" and (not r.get("check_in") or not r.get("check_out")))
    return {
        "category": "SUCCESS",
        "summary": {
            "employee_id": employee_no, "month": month, "present_days": present_days,
            "absent_days": absent_days, "late_marks": late_marks, "missing_punches": missing_punches,
        },
        "records": records,
    }


async def get_team_daily(session: AsyncSession, employee_nos: list[str], attendance_date: str) -> dict[str, Any]:
    return {"category": "SUCCESS", "entries": await attendance_repository.get_team_daily(session, employee_nos, attendance_date)}


async def get_pending_team_regularizations(session: AsyncSession, employee_nos: Optional[list[str]]) -> dict[str, Any]:
    return {"category": "SUCCESS", "requests": await attendance_repository.get_pending_team_regularizations(session, employee_nos)}


async def get_regularization_by_id(session: AsyncSession, request_id: int) -> dict[str, Any]:
    """Same rationale as leave_service.get_request_by_id -- used only to
    resolve a request's owner for the approve/reject authorization check,
    not exposed as a general lookup-by-ID."""
    request = await attendance_repository.get_regularization_request(session, request_id)
    if request is None:
        return {"category": "NOT_FOUND", "reason": "no regularization request found with that ID"}
    return {"category": "SUCCESS", "request": request}


def _validation_failure(
    category: str, reason: str, required_missing_fields: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Structured shape per spec §16 ("Validation Tool" -- validate_attendance_action):
    valid, validation_errors, warnings, required_missing_fields, eligible,
    action_summary -- mirrors leave_service._validation_failure exactly."""
    return {
        "category": category, "valid": False, "eligible": False,
        "validation_errors": [reason], "warnings": [], "required_missing_fields": required_missing_fields or [],
        "action_summary": None, "reason": reason,
    }


async def validate_regularization(
    session: AsyncSession, *, employee_no: str, attendance_date: str, check_in: str, check_out: str, reason: str,
) -> dict[str, Any]:
    if date_cls.fromisoformat(attendance_date) > date_cls.today():
        return _validation_failure("VALIDATION_ERROR", "cannot regularize a future date")
    if not reason or not reason.strip():
        return _validation_failure("VALIDATION_ERROR", "a reason is required for a regularization request", ["reason"])

    parsed_in, parsed_out = _parse_time(check_in), _parse_time(check_out)
    if parsed_in is None or parsed_out is None:
        return _validation_failure("VALIDATION_ERROR", "check_in/check_out must be HH:MM 24-hour times")
    if parsed_out <= parsed_in:
        return _validation_failure("VALIDATION_ERROR", "check_out must be after check_in")

    if await attendance_repository.has_pending_regularization(session, employee_no, attendance_date):
        return _validation_failure("CONFLICT", "a regularization request for this date is already pending")

    token = _compute_confirmation_token(employee_no, attendance_date, check_in, check_out)
    return {
        "category": "SUCCESS", "valid": True, "eligible": True,
        "validation_errors": [], "warnings": [], "required_missing_fields": [],
        "action_summary": f"Regularize {attendance_date}: check-in {check_in}, check-out {check_out} -- reason: {reason}",
        "confirmation_token": token,
    }


async def submit_regularization(
    session: AsyncSession, *, employee_no: str, attendance_date: str, check_in: str, check_out: str,
    reason: str, confirmation_token: str,
) -> dict[str, Any]:
    expected_token = _compute_confirmation_token(employee_no, attendance_date, check_in, check_out)
    if confirmation_token != expected_token:
        return {
            "category": "VALIDATION_ERROR",
            "reason": "confirmation_token does not match these parameters -- call validate_regularization_request again with the exact same parameters first",
        }

    revalidation = await validate_regularization(
        session, employee_no=employee_no, attendance_date=attendance_date,
        check_in=check_in, check_out=check_out, reason=reason,
    )
    if not revalidation.get("valid"):
        return revalidation

    request = await attendance_repository.create_regularization_request(
        session, employee_no=employee_no, attendance_date=attendance_date,
        requested_check_in=check_in, requested_check_out=check_out, reason=reason,
    )
    return {"category": "SUCCESS", "request": request}


async def _resolve_owned_regularization(session: AsyncSession, request_id: int, employee_no: str) -> Optional[dict]:
    """NOT_FOUND for both "doesn't exist" and "not yours" -- same
    enumeration-avoidance rationale as leave_service._resolve_owned_request."""
    request = await attendance_repository.get_regularization_request(session, request_id)
    if request is None or request["employee_no"] != employee_no:
        return None
    return request


async def withdraw_regularization(session: AsyncSession, *, employee_no: str, request_id: int) -> dict[str, Any]:
    request = await _resolve_owned_regularization(session, request_id, employee_no)
    if request is None:
        return {"category": "NOT_FOUND", "reason": "no regularization request found with that ID"}

    updated = await attendance_repository.transition_regularization_status(
        session, request_id=request_id, expected_status="PENDING", new_status="WITHDRAWN",
    )
    if updated is None:
        return {"category": "CONFLICT", "reason": "this request is no longer pending -- it may already have been decided"}
    return {"category": "SUCCESS", "request": updated}


async def approve_regularization(session: AsyncSession, *, approver_employee_no: str, request_id: int) -> dict[str, Any]:
    request = await attendance_repository.get_regularization_request(session, request_id)
    if request is None:
        return {"category": "NOT_FOUND", "reason": "no regularization request found with that ID"}

    updated = await attendance_repository.transition_regularization_status(
        session, request_id=request_id, expected_status="PENDING", new_status="APPROVED",
        approver_employee_no=approver_employee_no,
    )
    if updated is None:
        return {"category": "CONFLICT", "reason": "this request is no longer pending -- someone may have already acted on it"}

    await attendance_repository.apply_regularization_to_record(
        session, employee_no=updated["employee_no"], attendance_date=updated["attendance_date"],
        check_in=updated["requested_check_in"], check_out=updated["requested_check_out"],
    )
    return {"category": "SUCCESS", "request": updated}


async def reject_regularization(session: AsyncSession, *, approver_employee_no: str, request_id: int) -> dict[str, Any]:
    request = await attendance_repository.get_regularization_request(session, request_id)
    if request is None:
        return {"category": "NOT_FOUND", "reason": "no regularization request found with that ID"}

    updated = await attendance_repository.transition_regularization_status(
        session, request_id=request_id, expected_status="PENDING", new_status="REJECTED",
        approver_employee_no=approver_employee_no,
    )
    if updated is None:
        return {"category": "CONFLICT", "reason": "this request is no longer pending -- someone may have already acted on it"}
    return {"category": "SUCCESS", "request": updated}
