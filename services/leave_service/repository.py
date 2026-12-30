"""Read/write repository over userservice's OWN read-write DB's hrms_leave_* tables
(app/db/migrations/0003_leave_attendance.sql) -- NOT the synced HR DB."""
from datetime import date
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


def _to_date(value: str) -> date:
    """asyncpg's binary protocol requires an actual datetime.date object for a DATE-typed bind parameter, not an
    ISO string -- confirmed via a live 500 (asyncpg.exceptions.DataError: 'str' object has no attribute
    'toordinal')."""
    return date.fromisoformat(value)


_GET_BALANCES_SQL = text("""
    SELECT leave_type, year, granted, consumed, (granted - consumed) AS available
    FROM hrms_leave_balances
    WHERE employee_no = :employee_no AND year = :year
    ORDER BY leave_type
""")

_GET_BALANCE_ROW_SQL = text("""
    SELECT leave_type, year, granted, consumed, (granted - consumed) AS available
    FROM hrms_leave_balances
    WHERE employee_no = :employee_no AND leave_type = :leave_type AND year = :year
""")

_LEAVE_TYPE_EXISTS_SQL = text("SELECT 1 FROM hrms_leave_types WHERE name = :leave_type")

_GET_LEAVE_TYPES_SQL = text("""
    SELECT name, default_annual_days, requires_approval
    FROM hrms_leave_types
    ORDER BY name
""")

_GET_OWN_CALENDAR_SQL = text("""
    SELECT id, employee_no, leave_type, start_date, end_date, status
    FROM hrms_leave_requests
    WHERE employee_no = :employee_no
      AND status IN ('PENDING', 'APPROVED')
      AND start_date <= :end_date AND end_date >= :start_date
    ORDER BY start_date
""")

_GET_HOLIDAYS_SQL = text("""
    SELECT id, holiday_date, name, location
    FROM hrms_holidays
    WHERE holiday_date BETWEEN :start_date AND :end_date
      AND (CAST(:location AS TEXT) IS NULL OR location IS NULL OR location = CAST(:location AS TEXT))
    ORDER BY holiday_date
""")

_GET_HISTORY_SQL = text("""
    SELECT id, employee_no, leave_type, start_date, end_date, session, days_count,
           reason, status, approver_employee_no, created_at, updated_at
    FROM hrms_leave_requests
    WHERE employee_no = :employee_no
    ORDER BY start_date DESC
    LIMIT 100
""")

_GET_REQUEST_BY_ID_SQL = text("""
    SELECT id, employee_no, leave_type, start_date, end_date, session, days_count,
           reason, status, approver_employee_no, created_at, updated_at
    FROM hrms_leave_requests
    WHERE id = :request_id
""")

_GET_TEAM_CALENDAR_SQL = text("""
    SELECT lr.id, lr.employee_no, lr.leave_type, lr.start_date, lr.end_date, lr.status
    FROM hrms_leave_requests lr
    WHERE lr.employee_no = ANY(:employee_nos)
      AND lr.status = 'APPROVED'
      AND lr.end_date >= CURRENT_DATE - INTERVAL '30 days'
    ORDER BY lr.start_date
""")

# employee_nos=NULL means "no filter" (org-wide -- HR/executive), matching _GET_HOLIDAYS_SQL's existing
# CAST(...) IS NULL idiom for an optional filter.
_GET_PENDING_TEAM_SQL = text("""
    SELECT lr.id, lr.employee_no, lr.leave_type, lr.start_date, lr.end_date, lr.session,
           lr.days_count, lr.reason, lr.status, lr.created_at
    FROM hrms_leave_requests lr
    WHERE lr.status = 'PENDING'
      AND (CAST(:employee_nos AS TEXT[]) IS NULL OR lr.employee_no = ANY(:employee_nos))
    ORDER BY lr.created_at
""")

_OVERLAP_CHECK_SQL = text("""
    SELECT id FROM hrms_leave_requests
    WHERE employee_no = :employee_no
      AND status IN ('PENDING', 'APPROVED')
      AND start_date <= :end_date AND end_date >= :start_date
""")

_INSERT_REQUEST_SQL = text("""
    INSERT INTO hrms_leave_requests
        (employee_no, leave_type, start_date, end_date, session, days_count, reason, status)
    VALUES (:employee_no, :leave_type, :start_date, :end_date, :session, :days_count, :reason, 'PENDING')
    RETURNING id, employee_no, leave_type, start_date, end_date, session, days_count,
              reason, status, approver_employee_no, created_at, updated_at
""")

_CAS_STATUS_SQL = text("""
    UPDATE hrms_leave_requests
    SET status = :new_status, approver_employee_no = COALESCE(:approver_employee_no, approver_employee_no),
        updated_at = now()
    WHERE id = :request_id AND status = :expected_status
    RETURNING id, employee_no, leave_type, start_date, end_date, session, days_count,
              reason, status, approver_employee_no, created_at, updated_at
""")

_CONSUME_BALANCE_SQL = text("""
    UPDATE hrms_leave_balances
    SET consumed = consumed + :days_count, updated_at = now()
    WHERE employee_no = :employee_no AND leave_type = :leave_type AND year = :year
""")

_RESTORE_BALANCE_SQL = text("""
    UPDATE hrms_leave_balances
    SET consumed = consumed - :days_count, updated_at = now()
    WHERE employee_no = :employee_no AND leave_type = :leave_type AND year = :year
""")


def _row_to_dict(row: Any) -> dict:
    d = dict(row)
    for key, value in d.items():
        if isinstance(value, Decimal):
            d[key] = float(value)
        elif isinstance(value, date):
            d[key] = value.isoformat()
    return d


async def get_balances(session: AsyncSession, employee_no: str, year: int) -> list[dict]:
    rows = (await session.execute(_GET_BALANCES_SQL, {"employee_no": employee_no, "year": year})).mappings().all()
    return [_row_to_dict(r) for r in rows]


async def get_balance(session: AsyncSession, employee_no: str, leave_type: str, year: int) -> Optional[dict]:
    row = (await session.execute(
        _GET_BALANCE_ROW_SQL, {"employee_no": employee_no, "leave_type": leave_type, "year": year},
    )).mappings().first()
    return _row_to_dict(row) if row is not None else None


async def leave_type_exists(session: AsyncSession, leave_type: str) -> bool:
    row = (await session.execute(_LEAVE_TYPE_EXISTS_SQL, {"leave_type": leave_type})).first()
    return row is not None


async def get_leave_types(session: AsyncSession) -> list[dict]:
    """Leave types come from this authoritative table (seeded by the mock-greytHR migration), never hardcoded in
    the agent."""
    rows = (await session.execute(_GET_LEAVE_TYPES_SQL)).mappings().all()
    return [_row_to_dict(r) for r in rows]


async def get_own_calendar(session: AsyncSession, employee_no: str, start_date: str, end_date: str) -> list[dict]:
    """The employee's OWN pending/approved leave within a date range --
    distinct from get_team_calendar (a manager's reports) and get_history
    (every past request, no range, includes REJECTED/CANCELLED/WITHDRAWN)."""
    rows = (await session.execute(_GET_OWN_CALENDAR_SQL, {
        "employee_no": employee_no, "start_date": _to_date(start_date), "end_date": _to_date(end_date),
    })).mappings().all()
    return [_row_to_dict(r) for r in rows]


async def get_holidays(session: AsyncSession, start_date: str, end_date: str, location: Optional[str] = None) -> list[dict]:
    rows = (await session.execute(_GET_HOLIDAYS_SQL, {
        "start_date": _to_date(start_date), "end_date": _to_date(end_date), "location": location,
    })).mappings().all()
    return [_row_to_dict(r) for r in rows]


async def get_history(session: AsyncSession, employee_no: str) -> list[dict]:
    rows = (await session.execute(_GET_HISTORY_SQL, {"employee_no": employee_no})).mappings().all()
    return [_row_to_dict(r) for r in rows]


async def get_request(session: AsyncSession, request_id: int) -> Optional[dict]:
    row = (await session.execute(_GET_REQUEST_BY_ID_SQL, {"request_id": request_id})).mappings().first()
    return _row_to_dict(row) if row is not None else None


async def get_team_calendar(session: AsyncSession, employee_nos: list[str]) -> list[dict]:
    if not employee_nos:
        return []
    rows = (await session.execute(_GET_TEAM_CALENDAR_SQL, {"employee_nos": employee_nos})).mappings().all()
    return [_row_to_dict(r) for r in rows]


async def get_pending_requests(session: AsyncSession, employee_nos: Optional[list[str]]) -> list[dict]:
    """employee_nos=None means org-wide (no filter); an empty list means "no
    direct reports" and short-circuits to [] the same way get_team_calendar
    does, without a wasted round trip."""
    if employee_nos is not None and not employee_nos:
        return []
    rows = (await session.execute(_GET_PENDING_TEAM_SQL, {"employee_nos": employee_nos})).mappings().all()
    return [_row_to_dict(r) for r in rows]


async def has_overlapping_request(session: AsyncSession, employee_no: str, start_date: str, end_date: str) -> bool:
    row = (await session.execute(
        _OVERLAP_CHECK_SQL,
        {"employee_no": employee_no, "start_date": _to_date(start_date), "end_date": _to_date(end_date)},
    )).first()
    return row is not None


async def create_request(
    session: AsyncSession, *, employee_no: str, leave_type: str, start_date: str, end_date: str,
    session_type: str, days_count: float, reason: Optional[str],
) -> dict:
    row = (await session.execute(_INSERT_REQUEST_SQL, {
        "employee_no": employee_no, "leave_type": leave_type, "start_date": _to_date(start_date),
        "end_date": _to_date(end_date), "session": session_type, "days_count": days_count, "reason": reason,
    })).mappings().first()
    await session.commit()
    return _row_to_dict(row)


async def transition_status(
    session: AsyncSession, *, request_id: int, expected_status: str, new_status: str,
    approver_employee_no: Optional[str] = None,
) -> Optional[dict]:
    """Optimistic-concurrency status transition. Returns None (no commit
    needed -- nothing changed) if the row wasn't in expected_status any more."""
    row = (await session.execute(_CAS_STATUS_SQL, {
        "request_id": request_id, "expected_status": expected_status, "new_status": new_status,
        "approver_employee_no": approver_employee_no,
    })).mappings().first()
    if row is None:
        return None
    await session.commit()
    return _row_to_dict(row)


async def consume_balance(session: AsyncSession, *, employee_no: str, leave_type: str, year: int, days_count: float) -> None:
    await session.execute(_CONSUME_BALANCE_SQL, {
        "employee_no": employee_no, "leave_type": leave_type, "year": year, "days_count": days_count,
    })
    await session.commit()


async def restore_balance(session: AsyncSession, *, employee_no: str, leave_type: str, year: int, days_count: float) -> None:
    await session.execute(_RESTORE_BALANCE_SQL, {
        "employee_no": employee_no, "leave_type": leave_type, "year": year, "days_count": days_count,
    })
    await session.commit()
