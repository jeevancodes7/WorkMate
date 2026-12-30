"""services/leave_service/service.py -- Leave Service, its own top-level package per the spec's suggested
services/{user_service,leave_service,attendance_service} layout."""
import hashlib
from datetime import date as date_cls
from typing import Any, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from services.leave_service import repository as leave_repository



def _compute_confirmation_token(employee_no: str, leave_type: str, start_date: str, end_date: str, session_type: str) -> str:
    raw = f"{employee_no}|{leave_type}|{start_date}|{end_date}|{session_type}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _compute_days_count(start_date: str, end_date: str, session_type: str) -> Optional[float]:
    start = date_cls.fromisoformat(start_date)
    end = date_cls.fromisoformat(end_date)
    if end < start:
        return None
    span_days = (end - start).days + 1
    if session_type in ("first_half", "second_half"):
        return 0.5 if span_days == 1 else None
    return float(span_days)


async def get_balances(session: AsyncSession, employee_no: str, year: int) -> dict[str, Any]:
    return {"category": "SUCCESS", "balances": await leave_repository.get_balances(session, employee_no, year)}


async def get_history(session: AsyncSession, employee_no: str) -> dict[str, Any]:
    return {"category": "SUCCESS", "history": await leave_repository.get_history(session, employee_no)}


async def get_leave_types(session: AsyncSession) -> dict[str, Any]:
    return {"category": "SUCCESS", "leave_types": await leave_repository.get_leave_types(session)}


async def get_own_calendar(session: AsyncSession, employee_no: str, start_date: str, end_date: str) -> dict[str, Any]:
    return {
        "category": "SUCCESS",
        "entries": await leave_repository.get_own_calendar(session, employee_no, start_date, end_date),
    }


async def get_holidays(session: AsyncSession, start_date: str, end_date: str, location: Optional[str] = None) -> dict[str, Any]:
    return {"category": "SUCCESS", "holidays": await leave_repository.get_holidays(session, start_date, end_date, location)}


async def get_request_by_id(session: AsyncSession, request_id: int) -> dict[str, Any]:
    """Used by agentservice's approve/reject tools to resolve a request's owner before deciding whether the
    caller is authorized to act on it."""
    request = await leave_repository.get_request(session, request_id)
    if request is None:
        return {"category": "NOT_FOUND", "reason": "no leave request found with that ID"}
    return {"category": "SUCCESS", "request": request}


async def get_team_calendar(session: AsyncSession, employee_nos: list[str]) -> dict[str, Any]:
    return {"category": "SUCCESS", "entries": await leave_repository.get_team_calendar(session, employee_nos)}


async def get_pending_team_requests(session: AsyncSession, employee_nos: Optional[list[str]]) -> dict[str, Any]:
    return {"category": "SUCCESS", "requests": await leave_repository.get_pending_requests(session, employee_nos)}


def _validation_failure(category: str, reason: str, required_missing_fields: Optional[list[str]] = None) -> dict[str, Any]:
    """Structured shape per spec §9 ("Validation Tool"): valid, validation_errors, warnings,
    required_missing_fields, eligible, action_summary."""
    return {
        "category": category, "valid": False, "eligible": False,
        "validation_errors": [reason], "warnings": [], "required_missing_fields": required_missing_fields or [],
        "action_summary": None, "reason": reason,
    }


async def validate_request(
    session: AsyncSession, *, employee_no: str, leave_type: str, start_date: str, end_date: str, session_type: str,
) -> dict[str, Any]:
    if not await leave_repository.leave_type_exists(session, leave_type):
        available = [t["name"] for t in await leave_repository.get_leave_types(session)]
        return _validation_failure(
            "VALIDATION_ERROR", f"unknown leave type: {leave_type!r} -- available types: {available}",
        )

    days_count = _compute_days_count(start_date, end_date, session_type)
    if days_count is None:
        return _validation_failure(
            "VALIDATION_ERROR",
            "end_date is before start_date, or a half-day session was requested across more than one day",
        )

    if await leave_repository.has_overlapping_request(session, employee_no, start_date, end_date):
        return _validation_failure(
            "CONFLICT", "an existing pending or approved leave request already overlaps these dates",
        )

    year = date_cls.fromisoformat(start_date).year
    balance = await leave_repository.get_balance(session, employee_no, leave_type, year)
    if balance is None:
        return _validation_failure("NOT_FOUND", f"no {leave_type} balance on record for {employee_no} in {year}")
    if balance["available"] < days_count:
        return _validation_failure(
            "BUSINESS_RULE_FAILURE",
            f"insufficient balance: {days_count} day(s) requested, {balance['available']} available",
        )

    token = _compute_confirmation_token(employee_no, leave_type, start_date, end_date, session_type)
    balance_after = balance["available"] - days_count
    return {
        "category": "SUCCESS", "valid": True, "eligible": True,
        "validation_errors": [], "warnings": [], "required_missing_fields": [],
        "action_summary": (
            f"{days_count} day(s) of {leave_type} from {start_date} to {end_date} "
            f"({session_type}) -- balance after: {balance_after}"
        ),
        "confirmation_token": token, "days_count": days_count, "balance_after": balance_after,
    }


async def submit_request(
    session: AsyncSession, *, employee_no: str, leave_type: str, start_date: str, end_date: str,
    session_type: str, reason: Optional[str], confirmation_token: str,
) -> dict[str, Any]:
    expected_token = _compute_confirmation_token(employee_no, leave_type, start_date, end_date, session_type)
    if confirmation_token != expected_token:
        return {
            "category": "VALIDATION_ERROR",
            "reason": "confirmation_token does not match these parameters -- call validate_leave_request again with the exact same parameters first",
        }

    revalidation = await validate_request(
        session, employee_no=employee_no, leave_type=leave_type, start_date=start_date,
        end_date=end_date, session_type=session_type,
    )
    if not revalidation.get("valid"):
        return revalidation

    request = await leave_repository.create_request(
        session, employee_no=employee_no, leave_type=leave_type, start_date=start_date, end_date=end_date,
        session_type=session_type, days_count=revalidation["days_count"], reason=reason,
    )
    return {"category": "SUCCESS", "request": request}


async def _resolve_owned_request(session: AsyncSession, request_id: int, employee_no: str) -> Optional[dict]:
    """NOT_FOUND is returned uniformly for both "doesn't exist" and "exists but belongs to someone else" --
    deliberately, unlike the Employee agent's search precedent."""
    request = await leave_repository.get_request(session, request_id)
    if request is None or request["employee_no"] != employee_no:
        return None
    return request


async def withdraw_request(session: AsyncSession, *, employee_no: str, request_id: int) -> dict[str, Any]:
    request = await _resolve_owned_request(session, request_id, employee_no)
    if request is None:
        return {"category": "NOT_FOUND", "reason": "no leave request found with that ID"}

    updated = await leave_repository.transition_status(
        session, request_id=request_id, expected_status="PENDING", new_status="WITHDRAWN",
    )
    if updated is None:
        return {"category": "CONFLICT", "reason": "this request is no longer pending -- it may already have been decided or withdrawn"}
    return {"category": "SUCCESS", "request": updated}


async def cancel_request(session: AsyncSession, *, employee_no: str, request_id: int) -> dict[str, Any]:
    request = await _resolve_owned_request(session, request_id, employee_no)
    if request is None:
        return {"category": "NOT_FOUND", "reason": "no leave request found with that ID"}
    if request["status"] != "APPROVED":
        return {"category": "BUSINESS_RULE_FAILURE", "reason": "only an already-approved leave request can be cancelled -- use withdraw for a pending one"}

    updated = await leave_repository.transition_status(
        session, request_id=request_id, expected_status="APPROVED", new_status="CANCELLED",
    )
    if updated is None:
        return {"category": "CONFLICT", "reason": "this request is no longer approved -- it may already have been cancelled"}

    year = date_cls.fromisoformat(updated["start_date"]).year
    await leave_repository.restore_balance(
        session, employee_no=employee_no, leave_type=updated["leave_type"], year=year, days_count=updated["days_count"],
    )
    return {"category": "SUCCESS", "request": updated}


async def _resolve_pending_for_decision(session: AsyncSession, request_id: int) -> Optional[dict]:
    request = await leave_repository.get_request(session, request_id)
    if request is None:
        return None
    return request


async def approve_request(session: AsyncSession, *, approver_employee_no: str, request_id: int) -> dict[str, Any]:
    request = await _resolve_pending_for_decision(session, request_id)
    if request is None:
        return {"category": "NOT_FOUND", "reason": "no leave request found with that ID"}

    updated = await leave_repository.transition_status(
        session, request_id=request_id, expected_status="PENDING", new_status="APPROVED",
        approver_employee_no=approver_employee_no,
    )
    if updated is None:
        return {"category": "CONFLICT", "reason": "this request is no longer pending -- someone may have already acted on it"}

    year = date_cls.fromisoformat(updated["start_date"]).year
    await leave_repository.consume_balance(
        session, employee_no=updated["employee_no"], leave_type=updated["leave_type"], year=year,
        days_count=updated["days_count"],
    )
    return {"category": "SUCCESS", "request": updated}


async def reject_request(session: AsyncSession, *, approver_employee_no: str, request_id: int) -> dict[str, Any]:
    request = await _resolve_pending_for_decision(session, request_id)
    if request is None:
        return {"category": "NOT_FOUND", "reason": "no leave request found with that ID"}

    updated = await leave_repository.transition_status(
        session, request_id=request_id, expected_status="PENDING", new_status="REJECTED",
        approver_employee_no=approver_employee_no,
    )
    if updated is None:
        return {"category": "CONFLICT", "reason": "this request is no longer pending -- someone may have already acted on it"}
    return {"category": "SUCCESS", "request": updated}
