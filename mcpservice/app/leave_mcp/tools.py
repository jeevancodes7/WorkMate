"""Leave MCP -- read-only leave tools over the synthetic HR database.
Pending requests, request status and the holiday calendar return a clear
"not available" result."""
from typing import Any, Optional

from app.greythr import leave_query
from app.greythr.client import SyntheticHRClient

_client = SyntheticHRClient()


def register(mcp) -> None:
    @mcp.tool()
    async def get_leave_balance(employee_no: str, year: int) -> dict[str, Any]:
        """Leave balance for one employee/year. Envelope: {"category": str, "balances": [...]}."""
        return await leave_query.get_balance(_client, employee_no, year)

    @mcp.tool()
    async def get_leave_history(employee_no: str) -> dict[str, Any]:
        """Envelope: {"category": str, "history": [...]}. Defaults to the
        current calendar year -- GreytHR requires a date range this tool's
        signature doesn't take."""
        return await leave_query.get_history(_client, employee_no)

    @mcp.tool()
    async def get_team_leave_calendar(employee_nos: list[str], start_date: str, end_date: str) -> dict[str, Any]:
        """Leave transactions across a GIVEN list of employee_nos for a date
        range -- the caller resolves and authorizes that list before calling
        this. Backed by the "All employees - Leave Transactions" GreytHR GET
        endpoint (LEAVE_TRANSACTIONS_ALL_PATH) -- ONE call for everyone,
        never a per-employee loop. Envelope: {"category": str, "entries":
        [{"employee_no", "leave_records": [...]}...]}."""
        return await leave_query.get_bulk_leave_calendar(_client, employee_nos, start_date, end_date)

    @mcp.tool()
    async def get_pending_team_leave_requests(employee_nos: Optional[list[str]] = None) -> dict[str, Any]:
        """Not available yet (phase 1) -- no confirmed GreytHR path for this."""
        return await leave_query.not_available(employee_nos=employee_nos)

    @mcp.tool()
    async def get_leave_request_status(request_id: int) -> dict[str, Any]:
        """Not available yet (phase 1) -- no confirmed GreytHR path for this."""
        return await leave_query.not_available(request_id=request_id)

    @mcp.tool()
    async def get_leave_types(employee_no: str, year: int) -> dict[str, Any]:
        """Applicable leave types for one employee/year -- real, GreytHR-
        backed data (reuses get_balance's own confirmed-live call; see
        leave_query.get_leave_types's own docstring). Envelope:
        {"category": str, "leave_types": [{"leave_type": str}, ...]}."""
        return await leave_query.get_leave_types(_client, employee_no, year)

    @mcp.tool()
    async def get_leave_calendar(employee_no: str, start_date: str, end_date: str) -> dict[str, Any]:
        """Not available yet (phase 1) -- no confirmed GreytHR path for this."""
        return await leave_query.not_available(employee_no=employee_no, start_date=start_date, end_date=end_date)

    @mcp.tool()
    async def get_holiday_calendar(start_date: str, end_date: str, location: Optional[str] = None) -> dict[str, Any]:
        """Not available yet (phase 1) -- no confirmed GreytHR path for this."""
        return await leave_query.not_available(start_date=start_date, end_date=end_date, location=location)
