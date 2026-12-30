"""tool_calling_tools.query_employees -- the generic employee query tool's authorization wrapper."""
import pytest

from agentservice.app.agents.employee import tool_calling_tools
from app.agents.shared import access

MANAGER = {"employee_id": "MGR1", "role": "manager", "department": "Software Development"}
HOD = {"employee_id": "HOD1", "role": "hod", "department": "Software Development"}
HR = {"employee_id": "HR1", "role": "hr", "department": "Human Resources"}


def _raise_if_called(**kwargs):
    async def _fn(**_kwargs):
        raise AssertionError("raw_tools.query_employees must not be called when scope resolution denies the request")
    return _fn


@pytest.mark.asyncio
async def test_manager_is_denied_any_department_filter_even_their_own(monkeypatch):
    """Manager gets NO department scope at all, even their own -- per _resolve_department_scope's documented
    rule (RBAC matrix: "View Department Data" is HOD/HR/executive only, Manager only ever gets "View Team
    Data")."""
    monkeypatch.setattr(tool_calling_tools.raw_tools, "query_employees", _raise_if_called())

    result = await tool_calling_tools.query_employees(
        caller=MANAGER, token="tok",
        filters=[{"field": "department", "operator": "eq", "value": "Software Development"}],
    )

    assert "error" in result
    assert "not authorized" in result["error"]


@pytest.mark.asyncio
async def test_hod_is_denied_a_different_departments_filter(monkeypatch):
    monkeypatch.setattr(tool_calling_tools.raw_tools, "query_employees", _raise_if_called())

    result = await tool_calling_tools.query_employees(
        caller=HOD, token="tok",
        filters=[{"field": "department", "operator": "eq", "value": "Sales"}],
    )

    assert "error" in result
    assert "not authorized" in result["error"]


@pytest.mark.asyncio
async def test_hod_is_denied_their_own_departments_filter_too(monkeypatch):
    """HOD gets NO department scope at all anymore -- not even their own -- per the business-rule confirmation
    that an HOD's access must be bounded strictly by their reporting hierarchy."""
    monkeypatch.setattr(tool_calling_tools.raw_tools, "query_employees", _raise_if_called())

    result = await tool_calling_tools.query_employees(
        caller=HOD, token="tok",
        filters=[{"field": "department", "operator": "eq", "value": "Software Development"}],
    )

    assert "error" in result
    assert "not authorized" in result["error"]


@pytest.mark.asyncio
async def test_hr_department_filter_is_org_wide_and_allowed(monkeypatch):
    captured = {}

    async def _query_employees(**kwargs):
        captured.update(kwargs)
        return {"results": [], "last_synced_at": None}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "query_employees", _query_employees)

    result = await tool_calling_tools.query_employees(
        caller=HR, token="tok",
        filters=[{"field": "department", "operator": "eq", "value": "Sales"}],
    )

    assert "error" not in result
    assert captured["department"] == "Sales"


@pytest.mark.asyncio
async def test_specific_employee_id_filter_is_authorized_via_authorize(monkeypatch):
    async def _authorize(target, hierarchy, token):
        return {"allowed": target == "E-ALLOWED", "allowed_fields": None}

    async def _fetch_hierarchy_context(target, token):
        return None

    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(tool_calling_tools, "_fetch_hierarchy_context_or_raise", _fetch_hierarchy_context)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "query_employees", _raise_if_called())

    denied = await tool_calling_tools.query_employees(
        caller=MANAGER, token="tok",
        filters=[{"field": "employee_id", "operator": "eq", "value": "E-DENIED"}],
    )
    assert "error" in denied


@pytest.mark.asyncio
async def test_results_are_hc_stripped_before_reaching_the_llm(monkeypatch):
    async def _query_employees(**kwargs):
        return {
            "results": [{"employee_id": "MGR1", "name": "Self", "salary": 999999, "personal_mobile": "999"}],
            "last_synced_at": None,
        }

    monkeypatch.setattr(tool_calling_tools.raw_tools, "query_employees", _query_employees)

    result = await tool_calling_tools.query_employees(caller=MANAGER, token="tok")

    assert "salary" not in result["results"][0]
    assert result["results"][0]["personal_mobile"] == "999"
    assert result["results"][0]["name"] == "Self"


@pytest.mark.asyncio
async def test_no_scope_named_defaults_to_own_team_for_non_org_wide_role(monkeypatch):
    captured = {}

    async def _query_employees(**kwargs):
        captured.update(kwargs)
        return {"results": [], "last_synced_at": None}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "query_employees", _query_employees)

    await tool_calling_tools.query_employees(caller=MANAGER, token="tok", aggregate={"type": "count"})

    assert captured["manager_no"] == "MGR1"
    assert captured["department"] is None


@pytest.mark.parametrize("operator,expected", [
    ("eq", [("gte", "2024-01-01"), ("lte", "2024-12-31")]), ("gt", [("gt", "2024-12-31")]), ("lt", [("lt", "2024-01-01")])])
def test_a_joining_year_is_looked_up_by_joining_date(operator, expected):
    found = tool_calling_tools._joining_year_as_dates({"field": "joining_year", "operator": operator, "value": 2024})
    assert [(f["operator"], f["value"]) for f in found] == expected
    other = {"field": "gender", "operator": "eq", "value": "Male"}
    assert tool_calling_tools._joining_year_as_dates(other) == [other]
