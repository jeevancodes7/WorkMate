"""User MCP -- employee profile/directory/reporting-hierarchy tools, reading greytHR-shaped data from the
synthetic HR database (app/greythr/client.py)."""
from typing import Any, Optional

from app.greythr import employee_query, employee_stats
from app.greythr.client import SyntheticHRClient

_client = SyntheticHRClient()


def register(mcp) -> None:
    @mcp.tool()
    async def get_employee_profile(employee_no: str) -> dict[str, Any]:
        """Employee profile lookup. Envelope: {"profile": {...} | None, "last_synced_at": str|None}."""
        return await employee_query.get_profile(_client, employee_no)

    @mcp.tool()
    async def search_employees(
        name: Optional[str] = None,
        employee_no: Optional[str] = None,
        department: Optional[str] = None,
        designation: Optional[str] = None,
        work_location: Optional[str] = None,
        reporting_manager: Optional[str] = None,
        cost_center: Optional[str] = None,
    ) -> dict[str, Any]:
        """Employee search. Envelope: {"results": [...], "last_synced_at": str|None}."""
        return await employee_query.search(
            _client, name=name, employee_no=employee_no, department=department,
            designation=designation, work_location=work_location,
            reporting_manager=reporting_manager, cost_center=cost_center,
        )

    @mcp.tool()
    async def get_reporting_hierarchy(employee_no: str) -> dict[str, Any]:
        """One unified envelope serving both the /authorize scope check
        (target_department/target_cost_centre/manager_chain) and the user-facing
        hierarchy answer (direct_reports/manager_chain_entries). Envelope:
        {"target_employee_no", "target_department", "target_cost_centre",
         "manager_chain": [...], "manager_chain_entries": [...],
         "direct_reports": [...], "last_synced_at": str|None}."""
        return await employee_query.get_hierarchy(_client, employee_no)

    @mcp.tool()
    async def get_team_directory(
        manager_no: Optional[str] = None, department: Optional[str] = None,
        min_tenure_years: Optional[float] = None, max_tenure_years: Optional[float] = None,
    ) -> dict[str, Any]:
        """Envelope: {"entries": [...], "total_count": int, "last_synced_at":
        str|None}. UNCAPPED as of 2026-09-15 -- `entries` always contains
        every matching employee (`total_count` always equals `len(entries)`
        here; kept for response-shape stability with callers that compare
        the two). min/max_tenure_years filters by years since joining_date
        -- e.g. min_tenure_years=3 answers "who has more than 3 years
        experience.\""""
        return await employee_query.get_directory(
            _client, manager_no=manager_no, department=department,
            min_tenure_years=min_tenure_years, max_tenure_years=max_tenure_years,
        )

    @mcp.tool()
    async def count_employees(
        manager_no: Optional[str] = None, department: Optional[str] = None, has_manager: Optional[bool] = None,
        min_tenure_years: Optional[float] = None, max_tenure_years: Optional[float] = None,
    ) -> dict[str, Any]:
        """The exact count matching manager_no/department/has_manager/tenure.
        Envelope: {"count": int, "last_synced_at": str|None}. min/max_tenure_years
        filters by years since joining_date."""
        return await employee_stats.count(
            _client, manager_no=manager_no, department=department, has_manager=has_manager,
            min_tenure_years=min_tenure_years, max_tenure_years=max_tenure_years,
        )

    @mcp.tool()
    async def get_average_tenure(manager_no: Optional[str] = None, department: Optional[str] = None) -> dict[str, Any]:
        """Average AND median tenure (years since joining) for a filtered
        group. Envelope: {"headcount": int, "average_years": float|None,
        "median_years": float|None, "last_synced_at": str|None}."""
        return await employee_stats.average_tenure(_client, manager_no=manager_no, department=department)

    @mcp.tool()
    async def get_department_average_tenure() -> dict[str, Any]:
        """Average AND median tenure (years since joining) for EVERY
        department at once. Envelope: {"departments": {"<department name>":
        {"headcount": int, "average_years": float|None, "median_years": float|None}, ...},
        "last_synced_at": str|None}."""
        return await employee_stats.department_average_tenure(_client)

    @mcp.tool()
    async def get_tenure_distribution(manager_no: Optional[str] = None, department: Optional[str] = None) -> dict[str, Any]:
        """Headcount broken down into tenure bands -- 0-2, 3-5, 6-10, and
        10+ years since joining -- for ONE scope. Envelope: {"buckets":
        {"0-2": int, "3-5": int, "6-10": int, "10+": int}, "last_synced_at": str|None}."""
        return await employee_stats.tenure_distribution(_client, manager_no=manager_no, department=department)

    @mcp.tool()
    async def get_department_tenure_distribution() -> dict[str, Any]:
        """Tenure-band headcounts for EVERY department at once. Envelope:
        {"departments": {"<department name>": {"0-2": int, "3-5": int,
        "6-10": int, "10+": int}, ...}, "last_synced_at": str|None}."""
        return await employee_stats.department_tenure_distribution(_client)

    @mcp.tool()
    async def get_department_gender_distribution() -> dict[str, Any]:
        """Gender headcounts (male/female/unspecified) for EVERY department
        at once. Envelope: {"departments": {"<department name>":
        {"male": int, "female": int, "unspecified": int}, ...},
        "last_synced_at": str|None}."""
        return await employee_stats.department_gender_distribution(_client)

    @mcp.tool()
    async def list_departments() -> dict[str, Any]:
        """Every distinct department name that exists, with its headcount.
        Envelope: {"departments": [{"name": str, "headcount": int}, ...],
        "last_synced_at": str|None}."""
        return await employee_stats.list_departments(_client)

    @mcp.tool()
    async def list_managers() -> dict[str, Any]:
        """Every active employee, company-wide, who has at least one direct
        report -- with their direct_report_count. Same "list every X,
        company-wide" shape as list_departments, computed from ONE roster +
        ONE bulk org-tree fetch (same cost as get_management_status), not a
        get_management_status/get_reporting_hierarchy call per candidate.
        Envelope: {"managers": [{"employee_id": str, "name": str,
        "direct_report_count": int}, ...], "last_synced_at": str|None}."""
        return await employee_query.list_managers(_client)

    @mcp.tool()
    async def query_employees(
        filters: Optional[list[dict]] = None,
        group_by: Optional[str] = None,
        aggregate: Optional[dict] = None,
        sort: Optional[dict] = None,
        limit: Optional[int] = None,
        manager_no: Optional[str] = None,
        department: Optional[str] = None,
    ) -> dict[str, Any]:
        """General-purpose employee query over any GreytHR-available
        attribute not covered by a more specific tool above -- filters is a
        list of {"field", "operator", "value"} (operators: eq/neq/gt/gte/
        lt/lte/contains/in); group_by/aggregate (type: count/avg/sum/min/
        max, field) compute a result server-side rather than returning raw
        rows for the caller to tally. Row-level results are always bounded
        (never the full matched set) -- use aggregate for anything spanning
        many employees. `manager_no`/`department` here are the SAME
        pre-authorized scope boundary get_team_directory/count_employees
        already take -- this tool enforces nothing about WHO may see WHAT
        beyond narrowing to those two; the calling agent is responsible for
        resolving them from real authorization before calling this, exactly
        as it already does for the other scope-taking tools above.
        Envelope: {"results"|"aggregate": ..., "last_synced_at": str|None}."""
        return await employee_query.run_query(
            _client, manager_no=manager_no, department=department, filters=filters,
            group_by=group_by, aggregate=aggregate, sort=sort, limit=limit,
        )

    @mcp.tool()
    async def get_management_status(employee_nos: list[str]) -> dict[str, Any]:
        """For each given employee_no: whether they have anyone reporting to
        them (is_manager) and how many (direct_report_count) -- one call
        for a whole list, not one call per employee. Envelope:
        {"results": {employee_no: {"is_manager": bool, "direct_report_count": int}},
         "last_synced_at": str|None}."""
        return await employee_query.get_management_status(_client, employee_nos)

    @mcp.tool()
    async def get_bulk_hierarchy_context(employee_nos: list[str]) -> dict[str, Any]:
        """For each given employee_no: target_department/target_cost_centre/
        manager_chain (the /authorize-scope-check subset of
        get_reporting_hierarchy's envelope, never direct_reports/
        manager_chain_entries) -- one call for a whole list, not one
        get_reporting_hierarchy call per employee. Envelope:
        {"results": {employee_no: {"target_employee_no", "target_department",
        "target_cost_centre", "manager_chain": [...]}}, "last_synced_at": str|None}."""
        return await employee_query.get_bulk_hierarchy_context(_client, employee_nos)
