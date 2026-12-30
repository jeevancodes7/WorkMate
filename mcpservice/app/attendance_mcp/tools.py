"""Attendance MCP -- read-only attendance tools over the synthetic HR
database. Regularization lookups return "not available" and every
regularization write is refused."""
from typing import Any, Optional

from app.greythr import attendance_query
from app.greythr.client import SyntheticHRClient

_client = SyntheticHRClient()


def register(mcp) -> None:
    @mcp.tool()
    async def get_daily_attendance(employee_no: str, date: str) -> dict[str, Any]:
        """Envelope: {"category": str, "record": {...}}."""
        return await attendance_query.get_daily(_client, employee_no, date)

    @mcp.tool()
    async def get_attendance_status(employee_no: str, date: str) -> dict[str, Any]:
        """Envelope: {"category": str, "date": str, "status": str}."""
        return await attendance_query.get_status(_client, employee_no, date)

    @mcp.tool()
    async def get_swipe_details(employee_no: str, date: str) -> dict[str, Any]:
        """Envelope: {"category": str, "date": str, "check_in": str|null, "check_out": str|null}."""
        return await attendance_query.get_swipe_details(_client, employee_no, date)

    @mcp.tool()
    async def get_attendance_history(employee_no: str, start_date: str, end_date: str) -> dict[str, Any]:
        """Envelope: {"category": str, "records": [...]}."""
        return await attendance_query.get_history(_client, employee_no, start_date, end_date)

    @mcp.tool()
    async def get_working_hours(employee_no: str, start_date: str, end_date: str) -> dict[str, Any]:
        """Envelope: {"category": str, "daily": [{"date","working_hours"}...], "total_working_hours": float}."""
        return await attendance_query.get_working_hours(_client, employee_no, start_date, end_date)

    @mcp.tool()
    async def get_monthly_attendance(employee_no: str, month: str) -> dict[str, Any]:
        """month is "YYYY-MM". Envelope: {"category": str, "summary": {...}, "records": [...]}."""
        return await attendance_query.get_monthly(_client, employee_no, month)

    @mcp.tool()
    async def get_team_attendance(employee_nos: list[str], date: str) -> dict[str, Any]:
        """Aggregated single-day attendance across a GIVEN list of
        employee_nos -- a manager's direct reports, a department's roster,
        etc; the caller resolves and authorizes that list before calling
        this. Backed by the "All employees - Attendance Muster" GreytHR GET
        endpoint (ATTENDANCE_MUSTER_ALL_PATH) -- ONE call for everyone,
        never a per-employee loop. Envelope: {"category": str, "date": str,
        "summary": {status: count, ...}, "entries": [{"employee_no",
        "status", "error"}...]}."""
        return await attendance_query.get_bulk_attendance_summary(_client, employee_nos, date)

    @mcp.tool()
    async def get_team_attendance_summary(employee_nos: list[str], start_date: str, end_date: str) -> dict[str, Any]:
        """Aggregated attendance summary across a GIVEN list of employee_nos
        over a date range (single day, monthly, multi-month, yearly) --
        ONE roster fetch + ONE paginated bulk-Muster call for the whole
        range, never a per-day or per-employee loop. Does not compute
        late-in/early-out/exception/penalty counts or an attendance
        percentage (see the "note" field). Envelope: {"category": str,
        "start_date", "end_date", "authorized_team_size": int,
        "employees_with_records": int, "employees_missing_records":
        [employee_no...], "status_totals": {status: count, ...},
        "average_working_hours": float|None, "average_working_hours_basis_days": int,
        "shift_counts": [{"shift_name","shift_code","days"}...],
        "days_without_shift_data": int, "employees": [{"employee_no",
        "records_found", "expected_days", "status_counts", "average_working_hours",
        "shifts"}...], "note": str}."""
        return await attendance_query.get_team_attendance_summary(_client, employee_nos, start_date, end_date)

    @mcp.tool()
    async def get_pending_team_regularization_requests(employee_nos: Optional[list[str]] = None) -> dict[str, Any]:
        """Not available yet (phase 1) -- no confirmed GreytHR path for this."""
        return await attendance_query.not_available(employee_nos=employee_nos)

    @mcp.tool()
    async def get_attendance_summary(employee_no: str, start_date: str, end_date: str) -> dict[str, Any]:
        """Attendance summary/insights over a date range (day counts by
        status, lateIn/earlyOut/exception/penalty day counts, average
        work-hours/in-time/out-time) -- ONE confirmed-live GreytHR call
        (ATTENDANCE_INSIGHTS_PATH), never a per-month or per-day loop.
        Envelope: {"category": str, "start_date": str, "end_date": str,
        "status": [{"code","label","days"}...], "days": {...}, "averages": {...}}."""
        return await attendance_query.get_insights_summary(_client, employee_no, start_date, end_date)

    @mcp.tool()
    async def get_attendance_exceptions(employee_no: str, start_date: str, end_date: str) -> dict[str, Any]:
        """Envelope: {"category": str, "exceptions": [...]}."""
        return await attendance_query.get_exceptions(_client, employee_no, start_date, end_date)

    @mcp.tool()
    async def get_shift_details(employee_no: str, date: str) -> dict[str, Any]:
        """Envelope: {"category": str, "date": str, "shift": {...}}."""
        return await attendance_query.get_shift_details(_client, employee_no, date)

    @mcp.tool()
    async def get_regularization_status(request_id: int) -> dict[str, Any]:
        """Not available yet (phase 1) -- no confirmed GreytHR path for this."""
        return await attendance_query.not_available(request_id=request_id)

    @mcp.tool()
    async def get_regularization_request(request_id: int) -> dict[str, Any]:
        """Not available yet (phase 1) -- no confirmed GreytHR path for this."""
        return await attendance_query.not_available(request_id=request_id)

    @mcp.tool()
    async def validate_regularization_request(
        employee_no: str, date: str, check_in: str, check_out: str, reason: str,
    ) -> dict[str, Any]:
        """Refused unconditionally -- phase 1 is GET-only, no writes."""
        return await attendance_query.not_authorized(
            employee_no=employee_no, date=date, check_in=check_in, check_out=check_out, reason=reason,
        )

    @mcp.tool()
    async def submit_regularization_request(
        employee_no: str, date: str, check_in: str, check_out: str, reason: str, confirmation_token: str,
    ) -> dict[str, Any]:
        """Refused unconditionally -- phase 1 is GET-only, no writes."""
        return await attendance_query.not_authorized(
            employee_no=employee_no, date=date, check_in=check_in, check_out=check_out,
            reason=reason, confirmation_token=confirmation_token,
        )

    @mcp.tool()
    async def withdraw_regularization_request(employee_no: str, request_id: int) -> dict[str, Any]:
        """Refused unconditionally -- phase 1 is GET-only, no writes."""
        return await attendance_query.not_authorized(employee_no=employee_no, request_id=request_id)

    @mcp.tool()
    async def approve_regularization_request(approver_employee_no: str, request_id: int) -> dict[str, Any]:
        """Refused unconditionally -- phase 1 is GET-only, no writes."""
        return await attendance_query.not_authorized(approver_employee_no=approver_employee_no, request_id=request_id)

    @mcp.tool()
    async def reject_regularization_request(approver_employee_no: str, request_id: int) -> dict[str, Any]:
        """Refused unconditionally -- phase 1 is GET-only, no writes."""
        return await attendance_query.not_authorized(approver_employee_no=approver_employee_no, request_id=request_id)
