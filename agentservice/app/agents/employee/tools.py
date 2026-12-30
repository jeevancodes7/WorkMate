"""The employee lookups on mcpservice, one function each. No permission checks
here: tool_calling_tools.py makes those first. Read-only, and it must stay so:
BR-EI-010 forbids changing employee records."""
from typing import Any, Optional

from app.agents.shared import mcp_client


async def get_employee_profile(employee_no: str, token: Optional[str] = None) -> dict:
    """Envelope: {"profile": {...} | absent (404 raises MCPServiceError), "last_synced_at": str}."""
    return await mcp_client.call("get_employee_profile", {"employee_no": employee_no})


async def search_employees(token: Optional[str] = None, **filters: Any) -> dict:
    """Envelope: {"results": [...], "last_synced_at": str}.

    `token` unused -- see get_employee_profile's docstring."""
    params = {k: v for k, v in filters.items() if v is not None}
    return await mcp_client.call("search_employees", params)


async def get_reporting_hierarchy(employee_no: str, token: Optional[str] = None) -> dict:
    """One unified envelope serving two consumers: agent.py's _fetch_hierarchy_context
    (target_department/target_cost_centre/ manager_chain, for /authorize) and _retrieve's user-facing hierarchy
    answer."""
    return await mcp_client.call("get_reporting_hierarchy", {"employee_no": employee_no})


async def get_team_directory(token: Optional[str] = None, **filters: Any) -> dict:
    """Envelope: {"entries": [...], "last_synced_at": str}.

    `token` unused -- see get_employee_profile's docstring."""
    params = {k: v for k, v in filters.items() if v is not None}
    return await mcp_client.call("get_team_directory", params)


async def get_management_status(employee_nos: list[str], token: Optional[str] = None) -> dict:
    """Envelope: {"results": {employee_no: {"is_manager": bool, "direct_report_count": int}}, "last_synced_at": str}.

    `token` unused -- see get_employee_profile's docstring."""
    return await mcp_client.call("get_management_status", {"employee_nos": employee_nos})


async def count_employees(token: Optional[str] = None, **filters: Any) -> dict:
    """Envelope: {"count": int, "last_synced_at": str}.

    `token` unused -- see get_employee_profile's docstring."""
    params = {k: v for k, v in filters.items() if v is not None}
    return await mcp_client.call("count_employees", params)


async def get_average_tenure(token: Optional[str] = None, **filters: Any) -> dict:
    """Envelope: {"headcount": int, "average_years": float|None, "median_years": float|None, "last_synced_at": str}.

    `token` unused -- see get_employee_profile's docstring."""
    params = {k: v for k, v in filters.items() if v is not None}
    return await mcp_client.call("get_average_tenure", params)


async def get_department_average_tenure(token: Optional[str] = None) -> dict:
    """Envelope: {"departments": {"<name>": {"headcount": int, "average_years": float|None, "median_years": float|None}, ...}, "last_synced_at": str}.

    `token` unused -- see get_employee_profile's docstring."""
    return await mcp_client.call("get_department_average_tenure", {})


async def get_tenure_distribution(token: Optional[str] = None, **filters: Any) -> dict:
    """Envelope: {"buckets": {"0-2": int, "3-5": int, "6-10": int, "10+": int}, "last_synced_at": str}.

    `token` unused -- see get_employee_profile's docstring."""
    params = {k: v for k, v in filters.items() if v is not None}
    return await mcp_client.call("get_tenure_distribution", params)


async def get_department_tenure_distribution(token: Optional[str] = None) -> dict:
    """Envelope: {"departments": {"<name>": {"0-2": int, "3-5": int, "6-10": int, "10+": int}, ...}, "last_synced_at": str}.

    `token` unused -- see get_employee_profile's docstring."""
    return await mcp_client.call("get_department_tenure_distribution", {})


async def get_department_gender_distribution(token: Optional[str] = None) -> dict:
    """Envelope: {"departments": {"<name>": {"male": int, "female": int, "unspecified": int}, ...}, "last_synced_at": str}.

    `token` unused -- see get_employee_profile's docstring."""
    return await mcp_client.call("get_department_gender_distribution", {})


async def list_departments(token: Optional[str] = None) -> dict:
    """Envelope: {"departments": [{"name": str, "headcount": int}, ...], "last_synced_at": str}.

    `token` unused -- see get_employee_profile's docstring."""
    return await mcp_client.call("list_departments", {})


async def list_managers(token: Optional[str] = None) -> dict:
    """Envelope: {"managers": [{"employee_id": str, "name": str, "direct_report_count": int}, ...], "last_synced_at": str}.

    `token` unused -- see get_employee_profile's docstring."""
    return await mcp_client.call("list_managers", {})


async def query_employees(
    token: Optional[str] = None,
    manager_no: Optional[str] = None,
    department: Optional[str] = None,
    filters: Optional[list] = None,
    group_by: Optional[str] = None,
    aggregate: Optional[dict] = None,
    sort: Optional[dict] = None,
    limit: Optional[int] = None,
) -> dict:
    """General-purpose employee query. `manager_no`/`department` are the caller's ALREADY-RESOLVED, authorized
    scope boundary -- see tool_calling_tools.py's query_employees, which is the only caller of this function."""
    params = {
        "manager_no": manager_no, "department": department, "filters": filters,
        "group_by": group_by, "aggregate": aggregate, "sort": sort, "limit": limit,
    }
    return await mcp_client.call("query_employees", {k: v for k, v in params.items() if v is not None})