"""Read/write repository over userservice's OWN read-write DB's hrms_attendance_records /
hrms_regularization_requests tables (app/db/ migrations/0003_leave_attendance.sql)."""
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


def _to_date(value: str) -> date:
    """asyncpg's binary protocol requires an actual datetime.date object for a DATE-typed bind parameter, not an
    ISO string -- confirmed via a live 500."""
    return date.fromisoformat(value)


def _to_time(value: Optional[str]) -> Optional[time]:
    """Same rationale as _to_date, for TIME-typed columns."""
    if value is None:
        return None
    try:
        return datetime.strptime(value, "%H:%M").time()
    except ValueError:
        return datetime.strptime(value, "%H:%M:%S").time()

_GET_DAILY_SQL = text("""
    SELECT employee_no, attendance_date, status, check_in, check_out, working_hours
    FROM hrms_attendance_records
    WHERE employee_no = :employee_no AND attendance_date = :attendance_date
""")

_GET_MONTHLY_SQL = text("""
    SELECT employee_no, attendance_date, status, check_in, check_out, working_hours
    FROM hrms_attendance_records
    WHERE employee_no = :employee_no
      AND attendance_date >= :month_start AND attendance_date < :month_end
    ORDER BY attendance_date
""")

_GET_RANGE_SQL = text("""
    SELECT employee_no, attendance_date, status, check_in, check_out, working_hours
    FROM hrms_attendance_records
    WHERE employee_no = :employee_no
      AND attendance_date >= :start_date AND attendance_date <= :end_date
    ORDER BY attendance_date
""")

_GET_TEAM_DAILY_SQL = text("""
    SELECT employee_no, attendance_date, status, check_in, check_out, working_hours
    FROM hrms_attendance_records
    WHERE employee_no = ANY(:employee_nos) AND attendance_date = :attendance_date
    ORDER BY employee_no
""")


_UPSERT_RECORD_SQL = text("""
    INSERT INTO hrms_attendance_records (employee_no, attendance_date, status, check_in, check_out, working_hours)
    VALUES (:employee_no, :attendance_date, 'present', :check_in, :check_out, :working_hours)
    ON CONFLICT (employee_no, attendance_date) DO UPDATE SET
        status = 'present', check_in = EXCLUDED.check_in, check_out = EXCLUDED.check_out,
        working_hours = EXCLUDED.working_hours, updated_at = now()
""")

_EXISTING_REGULARIZATION_SQL = text("""
    SELECT id FROM hrms_regularization_requests
    WHERE employee_no = :employee_no AND attendance_date = :attendance_date AND status = 'PENDING'
""")

_GET_PENDING_TEAM_REG_SQL = text("""
    SELECT id, employee_no, attendance_date, requested_check_in, requested_check_out,
           reason, status, created_at
    FROM hrms_regularization_requests
    WHERE status = 'PENDING'
      AND (CAST(:employee_nos AS TEXT[]) IS NULL OR employee_no = ANY(:employee_nos))
    ORDER BY created_at
""")

_GET_REG_REQUEST_BY_ID_SQL = text("""
    SELECT id, employee_no, attendance_date, requested_check_in, requested_check_out,
           reason, status, approver_employee_no, created_at, updated_at
    FROM hrms_regularization_requests
    WHERE id = :request_id
""")

_INSERT_REG_REQUEST_SQL = text("""
    INSERT INTO hrms_regularization_requests
        (employee_no, attendance_date, requested_check_in, requested_check_out, reason, status)
    VALUES (:employee_no, :attendance_date, :requested_check_in, :requested_check_out, :reason, 'PENDING')
    RETURNING id, employee_no, attendance_date, requested_check_in, requested_check_out,
              reason, status, approver_employee_no, created_at, updated_at
""")

_CAS_REG_STATUS_SQL = text("""
    UPDATE hrms_regularization_requests
    SET status = :new_status, approver_employee_no = COALESCE(:approver_employee_no, approver_employee_no),
        updated_at = now()
    WHERE id = :request_id AND status = :expected_status
    RETURNING id, employee_no, attendance_date, requested_check_in, requested_check_out,
              reason, status, approver_employee_no, created_at, updated_at
""")


def _row_to_dict(row: Any) -> dict:
    d = dict(row)
    for key, value in d.items():
        if isinstance(value, Decimal):
            d[key] = float(value)
        elif isinstance(value, date):
            d[key] = value.isoformat()
        elif hasattr(value, "isoformat") and not isinstance(value, str):
            d[key] = value.isoformat()
    return d


async def get_daily(session: AsyncSession, employee_no: str, attendance_date: str) -> Optional[dict]:
    row = (await session.execute(
        _GET_DAILY_SQL, {"employee_no": employee_no, "attendance_date": _to_date(attendance_date)},
    )).mappings().first()
    return _row_to_dict(row) if row is not None else None


async def get_monthly(session: AsyncSession, employee_no: str, month_date: str) -> list[dict]:
    """month_date is the first day of the target month ("YYYY-MM-01")."""
    start = _to_date(month_date)
    end = date(start.year + (start.month // 12), (start.month % 12) + 1, 1)
    rows = (await session.execute(
        _GET_MONTHLY_SQL, {"employee_no": employee_no, "month_start": start, "month_end": end},
    )).mappings().all()
    return [_row_to_dict(r) for r in rows]


async def get_range(session: AsyncSession, employee_no: str, start_date: str, end_date: str) -> list[dict]:
    """General date-range query -- backs get_attendance_history, get_working_hours, and
    get_attendance_exceptions, each of which just interprets/filters this same row shape differently at the
    service layer, rather than three."""
    rows = (await session.execute(_GET_RANGE_SQL, {
        "employee_no": employee_no, "start_date": _to_date(start_date), "end_date": _to_date(end_date),
    })).mappings().all()
    return [_row_to_dict(r) for r in rows]


async def get_team_daily(session: AsyncSession, employee_nos: list[str], attendance_date: str) -> list[dict]:
    if not employee_nos:
        return []
    rows = (await session.execute(
        _GET_TEAM_DAILY_SQL, {"employee_nos": employee_nos, "attendance_date": _to_date(attendance_date)},
    )).mappings().all()
    return [_row_to_dict(r) for r in rows]


async def get_pending_team_regularizations(session: AsyncSession, employee_nos: Optional[list[str]]) -> list[dict]:
    """employee_nos=None means org-wide (no filter, HR/executive); an empty
    list means "no direct reports" and short-circuits to [] the same way
    get_team_daily does, without a wasted round trip."""
    if employee_nos is not None and not employee_nos:
        return []
    rows = (await session.execute(_GET_PENDING_TEAM_REG_SQL, {"employee_nos": employee_nos})).mappings().all()
    return [_row_to_dict(r) for r in rows]


async def has_pending_regularization(session: AsyncSession, employee_no: str, attendance_date: str) -> bool:
    row = (await session.execute(
        _EXISTING_REGULARIZATION_SQL, {"employee_no": employee_no, "attendance_date": _to_date(attendance_date)},
    )).first()
    return row is not None


async def get_regularization_request(session: AsyncSession, request_id: int) -> Optional[dict]:
    row = (await session.execute(_GET_REG_REQUEST_BY_ID_SQL, {"request_id": request_id})).mappings().first()
    return _row_to_dict(row) if row is not None else None


async def create_regularization_request(
    session: AsyncSession, *, employee_no: str, attendance_date: str,
    requested_check_in: Optional[str], requested_check_out: Optional[str], reason: str,
) -> dict:
    row = (await session.execute(_INSERT_REG_REQUEST_SQL, {
        "employee_no": employee_no, "attendance_date": _to_date(attendance_date),
        "requested_check_in": _to_time(requested_check_in), "requested_check_out": _to_time(requested_check_out),
        "reason": reason,
    })).mappings().first()
    await session.commit()
    return _row_to_dict(row)


async def transition_regularization_status(
    session: AsyncSession, *, request_id: int, expected_status: str, new_status: str,
    approver_employee_no: Optional[str] = None,
) -> Optional[dict]:
    row = (await session.execute(_CAS_REG_STATUS_SQL, {
        "request_id": request_id, "expected_status": expected_status, "new_status": new_status,
        "approver_employee_no": approver_employee_no,
    })).mappings().first()
    if row is None:
        return None
    await session.commit()
    return _row_to_dict(row)


async def apply_regularization_to_record(
    session: AsyncSession, *, employee_no: str, attendance_date: str,
    check_in: Optional[str], check_out: Optional[str],
) -> None:
    """Applied only once a regularization request is APPROVED -- writes/ overwrites that day's attendance record
    with the corrected punches. working_hours is computed here in Python, not via SQL EXTRACT."""
    parsed_in, parsed_out = _to_time(check_in), _to_time(check_out)
    working_hours = None
    if parsed_in is not None and parsed_out is not None:
        delta = datetime.combine(date.min, parsed_out) - datetime.combine(date.min, parsed_in)
        working_hours = round(delta.total_seconds() / 3600.0, 2)
    await session.execute(_UPSERT_RECORD_SQL, {
        "employee_no": employee_no, "attendance_date": _to_date(attendance_date),
        "check_in": parsed_in, "check_out": parsed_out, "working_hours": working_hours,
    })
    await session.commit()
