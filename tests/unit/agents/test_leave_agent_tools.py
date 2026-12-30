"""Leave Agent tool_calling_tools.py -- RBAC and self-service-scoping tests, same
monkeypatch-by-same-module-import convention as test_tool_calling_tools.py."""
import asyncio

import pytest
from fastmcp.exceptions import McpError

from agentservice.app.agents.leave import tool_calling_tools
from security.keycloak_integration.authorization import is_target_in_scope
from app.agents.shared import access, teams

EMPLOYEE = {"employee_id": "WMI901", "role": "employee", "department": "Software Development"}
MANAGER = {"employee_id": "WMI839", "role": "manager", "department": "Software Development"}
HOD = {"employee_id": "HOD1", "role": "hod", "department": "Software Development"}
HR = {"employee_id": "HR1", "role": "hr", "department": "Human Resources"}
EXECUTIVE = {"employee_id": "EXEC1", "role": "executive", "department": "Executive Leadership"}


def _authorize_via_real_scope_check(caller):
    """Unlike this file's other tests (which mock `_authorize` with a hand-rolled reimplementation of the scope
    rule), this drives the REAL is_target_in_scope() -- the single authoritative RBAC decision function."""
    async def _authorize(target, hierarchy_context, token):
        claims = {"role": caller["role"], "employee_id": caller["employee_id"], "department": caller["department"]}
        return {"allowed": is_target_in_scope(claims, target, hierarchy_context)}
    return _authorize


def test_write_tools_do_not_exist():
    """GET-only, as of 2026-09-18 -- the write tools this test used to require (the direct opposite assertion)
    were removed entirely, not just excluded from production's tool list."""
    exposed = set(dir(tool_calling_tools))
    for name in ("validate_leave_request", "submit_leave_request", "cancel_leave_request",
                 "withdraw_leave_request", "approve_leave_request", "reject_leave_request"):
        assert name not in exposed


def test_stub_tools_are_excluded_from_the_models_enabled_tool_list():
    """get_pending_ team_leave_requests/get_holiday_calendar/get_leave_request_status were (and still are)
    unconditional not_available() stubs."""
    from agentservice.app.agents.leave import graph as leave_graph

    for stub_name in ("get_pending_team_leave_requests", "get_holiday_calendar", "get_leave_request_status"):
        assert stub_name not in leave_graph.AGENT._ENABLED_TOOLS
        assert stub_name not in leave_graph.AGENT._TOOL_DISPATCH
        assert all(s["function"]["name"] != stub_name for s in leave_graph.AGENT._ENABLED_TOOL_SCHEMAS)

    for live_name in (
        "get_leave_balance", "get_leave_history", "get_team_leave_calendar",
        "get_department_leave_calendar", "get_leave_calendar", "get_current_date", "get_leave_types",
    ):
        assert live_name in leave_graph.AGENT._ENABLED_TOOLS
        assert live_name in leave_graph.AGENT._TOOL_DISPATCH
        assert any(s["function"]["name"] == live_name for s in leave_graph.AGENT._ENABLED_TOOL_SCHEMAS)


# =====================================================================
# get_leave_types -- real GreytHR-backed implementation (2026-10-01).
# =====================================================================

def test_get_leave_types_is_enabled_and_live():
    """Confirms exactly ONE production implementation exists (schema +
    dispatch + enabled registry entry), and that it is reachable by the
    model -- the opposite of the old stub's exclusion."""
    from agentservice.app.agents.leave import graph as leave_graph

    assert "get_leave_types" in leave_graph.AGENT._ENABLED_TOOLS
    assert "get_leave_types" in leave_graph.AGENT._TOOL_DISPATCH
    # Identity (`is`) comparison against this test file's own `tool_calling_ tools` import would compare two
    # separately-imported module instances (agentservice.app... vs this repo's bare app... import path).
    dispatched = leave_graph.AGENT._TOOL_DISPATCH["get_leave_types"]
    assert dispatched.__name__ == "get_leave_types"
    schema = next(s for s in leave_graph.AGENT._ENABLED_TOOL_SCHEMAS if s["function"]["name"] == "get_leave_types")
    assert "guessing" not in schema["function"]["description"]
    assert "employee_no" in schema["function"]["parameters"]["properties"]
    assert "year" in schema["function"]["parameters"]["properties"]


@pytest.mark.asyncio
async def test_get_leave_types_always_uses_callers_own_id_by_default(monkeypatch):
    seen = {}

    async def _get_leave_types(employee_no, year, token=None):
        seen["employee_no"] = employee_no
        seen["year"] = year
        return {"category": "SUCCESS", "leave_types": [{"leave_type": "Casual Leave"}]}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_leave_types", _get_leave_types)

    result = await tool_calling_tools.get_leave_types(caller=EMPLOYEE, token="tok", year=2026)

    assert seen["employee_no"] == "WMI901"
    assert result["leave_types"] == [{"leave_type": "Casual Leave"}]


@pytest.mark.asyncio
async def test_get_leave_types_defaults_year_to_current_year(monkeypatch):
    from datetime import date

    seen = {}

    async def _get_leave_types(employee_no, year, token=None):
        seen["year"] = year
        return {"category": "SUCCESS", "leave_types": []}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_leave_types", _get_leave_types)

    await tool_calling_tools.get_leave_types(caller=EMPLOYEE, token="tok")

    assert seen["year"] == date.today().year


@pytest.mark.asyncio
async def test_manager_can_read_a_direct_reports_leave_types_via_real_scope_check(monkeypatch):
    """Same authorized-scope rule as get_leave_balance -- not a new or
    weaker authorization path."""
    async def _get_bulk_hierarchy_context(employee_nos, token=None):
        return {"results": {en.upper(): {
            "target_department": "Software Development", "target_cost_centre": None,
            "manager_chain": ["WMI839"],
        } for en in employee_nos}}

    async def _get_leave_types(employee_no, year, token=None):
        return {"category": "SUCCESS", "leave_types": [{"leave_type": "Earned Leave"}], "employee_no": employee_no}

    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _get_bulk_hierarchy_context)
    monkeypatch.setattr(access, "authorize", _authorize_via_real_scope_check(MANAGER))
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_leave_types", _get_leave_types)

    result = await tool_calling_tools.get_leave_types(caller=MANAGER, token="tok", employee_no="WMI901", year=2026)

    assert result["category"] == "SUCCESS"
    assert result["employee_no"] == "WMI901"


@pytest.mark.asyncio
async def test_manager_cannot_read_an_unrelated_employees_leave_types(monkeypatch):
    async def _get_bulk_hierarchy_context(employee_nos, token=None):
        return {"results": {en.upper(): {
            "target_department": "Finance", "target_cost_centre": None, "manager_chain": ["SOME_OTHER_MANAGER"],
        } for en in employee_nos}}

    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _get_bulk_hierarchy_context)
    monkeypatch.setattr(access, "authorize", _authorize_via_real_scope_check(MANAGER))

    result = await tool_calling_tools.get_leave_types(caller=MANAGER, token="tok", employee_no="E555", year=2026)

    assert "error" in result
    assert "no records found" in result["error"]


@pytest.mark.asyncio
async def test_get_leave_types_identity_resolution_annotation_still_reaches_this_tool(monkeypatch):
    """Centralized identity resolution threads a resolved employee_no into the window text, same as every other
    Leave tool -- this just confirms the model-supplied employee_no argument."""
    seen = {}

    async def _get_leave_types(employee_no, year, token=None):
        seen["employee_no"] = employee_no
        return {"category": "SUCCESS", "leave_types": []}

    monkeypatch.setattr(access, "authorize", _authorize_via_real_scope_check(MANAGER))

    async def _get_bulk_hierarchy_context(employee_nos, token=None):
        return {"results": {en.upper(): {
            "target_department": "Software Development", "target_cost_centre": None,
            "manager_chain": ["WMI839"],
        } for en in employee_nos}}

    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _get_bulk_hierarchy_context)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_leave_types", _get_leave_types)

    await tool_calling_tools.get_leave_types(caller=MANAGER, token="tok", employee_no="WMI464", year=2026)

    assert seen["employee_no"] == "WMI464"


def test_search_employees_is_not_a_leave_capability():
    """A narrow search_employees copy was briefly added here, then removed per explicit architectural direction."""
    assert "search_employees" not in set(dir(tool_calling_tools))
    assert "search_employees" not in raw_tools_module_names()


def raw_tools_module_names() -> set[str]:
    from agentservice.app.agents.leave import tools as raw_tools
    return set(dir(raw_tools))


@pytest.mark.asyncio
async def test_get_leave_balance_always_uses_callers_own_id(monkeypatch):
    seen = {}

    async def _get_leave_balance(employee_no, year, token=None):
        seen["employee_no"] = employee_no
        return {"category": "SUCCESS", "balances": []}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_leave_balance", _get_leave_balance)

    await tool_calling_tools.get_leave_balance(caller=EMPLOYEE, token="tok", year=2026)

    assert seen["employee_no"] == "WMI901"


@pytest.mark.asyncio
async def test_hod_can_read_an_indirect_reports_leave_balance_via_real_scope_check(monkeypatch):
    """HOD scope = own + team ONLY (department scope removed -- see authorization.py's _ROLE_SCOPES docstring
    for the business-rule reasoning)."""
    async def _get_bulk_hierarchy_context(employee_nos, token=None):
        return {"results": {en.upper(): {
            "target_department": "Software Development", "target_cost_centre": None,
            "manager_chain": ["M_DIRECT", "HOD1", "M0"],
        } for en in employee_nos}}

    async def _get_leave_balance(employee_no, year, token=None):
        return {"category": "SUCCESS", "balances": [], "employee_no": employee_no}

    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _get_bulk_hierarchy_context)
    monkeypatch.setattr(access, "authorize", _authorize_via_real_scope_check(HOD))
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_leave_balance", _get_leave_balance)

    result = await tool_calling_tools.get_leave_balance(caller=HOD, token="tok", employee_no="WMI901", year=2026)

    assert result["category"] == "SUCCESS"
    assert result["employee_no"] == "WMI901"


@pytest.mark.asyncio
async def test_hod_cannot_read_a_same_department_non_reports_leave_balance(monkeypatch):
    """A target in the HOD's OWN department, but NOT in their manager_chain at any depth, is now denied -- this
    used to be allowed via flat department-string matching."""
    async def _get_bulk_hierarchy_context(employee_nos, token=None):
        return {"results": {en.upper(): {
            "target_department": "Software Development", "target_cost_centre": None,
            "manager_chain": ["SOMEONE_ELSE"],
        } for en in employee_nos}}

    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _get_bulk_hierarchy_context)
    monkeypatch.setattr(access, "authorize", _authorize_via_real_scope_check(HOD))

    result = await tool_calling_tools.get_leave_balance(caller=HOD, token="tok", employee_no="WMI901", year=2026)

    assert "error" in result


@pytest.mark.asyncio
async def test_hod_cannot_read_a_leave_balance_outside_their_department_and_team(monkeypatch):
    """HOD must NOT have organization-wide access -- a target in a
    different department AND not in the HOD's manager_chain stays denied,
    via the REAL is_target_in_scope."""
    async def _get_bulk_hierarchy_context(employee_nos, token=None):
        return {"results": {en.upper(): {
            "target_department": "Finance", "target_cost_centre": None, "manager_chain": ["SOMEONE_ELSE"],
        } for en in employee_nos}}

    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _get_bulk_hierarchy_context)
    monkeypatch.setattr(access, "authorize", _authorize_via_real_scope_check(HOD))

    result = await tool_calling_tools.get_leave_balance(caller=HOD, token="tok", employee_no="E999", year=2026)

    assert "error" in result
    assert "no records found" in result["error"]


@pytest.mark.asyncio
async def test_manager_cannot_read_a_same_department_non_reportees_leave_balance(monkeypatch):
    """Manager scope must NOT include "department" -- unlike HOD above, a
    same-department target who is NOT in the manager's own manager_chain
    must be denied, via the REAL is_target_in_scope."""
    async def _get_bulk_hierarchy_context(employee_nos, token=None):
        return {"results": {en.upper(): {
            "target_department": "Software Development", "target_cost_centre": None, "manager_chain": ["SOME_OTHER_MANAGER"],
        } for en in employee_nos}}

    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _get_bulk_hierarchy_context)
    monkeypatch.setattr(access, "authorize", _authorize_via_real_scope_check(MANAGER))

    result = await tool_calling_tools.get_leave_balance(caller=MANAGER, token="tok", employee_no="E555", year=2026)

    assert "error" in result
    assert "no records found" in result["error"]


@pytest.mark.asyncio
async def test_executive_can_read_any_employees_leave_balance(monkeypatch):
    """Executive scope includes organization-wide, same as HR -- a target
    with no relationship to the caller at all is still readable, via the
    REAL is_target_in_scope (guards against a hardcoded HR-only check)."""
    async def _get_bulk_hierarchy_context(employee_nos, token=None):
        return {"results": {en.upper(): {
            "target_department": "Finance", "target_cost_centre": None, "manager_chain": [],
        } for en in employee_nos}}

    async def _get_leave_balance(employee_no, year, token=None):
        return {"category": "SUCCESS", "balances": [], "employee_no": employee_no}

    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _get_bulk_hierarchy_context)
    monkeypatch.setattr(access, "authorize", _authorize_via_real_scope_check(EXECUTIVE))
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_leave_balance", _get_leave_balance)

    result = await tool_calling_tools.get_leave_balance(caller=EXECUTIVE, token="tok", employee_no="E999", year=2026)

    assert result["category"] == "SUCCESS"
    assert result["employee_no"] == "E999"


# get_leave_calendar fix. Live failure: leave calendar for named employees (WMI905/WMI901/WMI895) failed while
# leave history for the SAME employees worked.

@pytest.mark.asyncio
async def test_get_leave_calendar_uses_the_working_bulk_endpoint_not_the_broken_stub(monkeypatch):
    async def _bulk_calendar(employee_nos, start_date, end_date, token=None):
        assert employee_nos == ["WMI901"]
        return {"category": "SUCCESS", "entries": [
            {"employee_no": "WMI901", "leave_records": [{"leave_type": "Casual Leave", "start_date": "2026-09-01"}]},
        ]}

    async def _broken_stub(*args, **kwargs):
        raise AssertionError("must never call the broken single-employee get_leave_calendar stub")

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_team_leave_calendar", _bulk_calendar)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_leave_calendar", _broken_stub)

    result = await tool_calling_tools.get_leave_calendar(
        caller=EMPLOYEE, token="tok", start_date="2026-09-01", end_date="2026-09-30",
    )

    assert result["category"] == "SUCCESS"
    assert result["employee_no"] == "WMI901"
    assert result["records"] == [{"leave_type": "Casual Leave", "start_date": "2026-09-01"}]


@pytest.mark.asyncio
async def test_get_leave_calendar_for_authorized_named_employee(monkeypatch):
    """The exact live scenario: a manager naming an authorized direct
    report's leave calendar (not their own)."""
    async def _authorize(target, hierarchy, token):
        return {"allowed": True}

    async def _bulk_hierarchy_context(employee_nos, token=None):
        return {"results": {en.upper(): {"target_department": "Software Development", "target_cost_centre": None,
                                          "manager_chain": ["WMI839"]} for en in employee_nos}}

    async def _bulk_calendar(employee_nos, start_date, end_date, token=None):
        assert employee_nos == ["WMI905"]
        return {"category": "SUCCESS", "entries": [
            {"employee_no": "WMI905", "leave_records": [{"leave_type": "Sick Leave", "start_date": "2026-09-10"}]},
        ]}

    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _bulk_hierarchy_context)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_team_leave_calendar", _bulk_calendar)

    result = await tool_calling_tools.get_leave_calendar(
        caller=MANAGER, token="tok", start_date="2026-09-01", end_date="2026-09-30", employee_no="WMI905",
    )

    assert result["category"] == "SUCCESS"
    assert result["employee_no"] == "WMI905"
    assert result["records"][0]["leave_type"] == "Sick Leave"


@pytest.mark.asyncio
async def test_get_leave_calendar_denies_unauthorized_named_employee(monkeypatch):
    async def _authorize(target, hierarchy, token):
        return {"allowed": False}

    async def _bulk_hierarchy_context(employee_nos, token=None):
        return {"results": {en.upper(): {"target_department": "Finance", "target_cost_centre": None,
                                          "manager_chain": ["SOMEONE_ELSE"]} for en in employee_nos}}

    calls = []

    async def _bulk_calendar(employee_nos, start_date, end_date, token=None):
        calls.append(employee_nos)
        return {"category": "SUCCESS", "entries": []}

    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _bulk_hierarchy_context)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_team_leave_calendar", _bulk_calendar)

    result = await tool_calling_tools.get_leave_calendar(
        caller=MANAGER, token="tok", start_date="2026-09-01", end_date="2026-09-30", employee_no="OUTSIDER",
    )

    assert "error" in result
    assert calls == []  # denied before ever reaching GreytHR


@pytest.mark.asyncio
async def test_get_leave_calendar_missing_entry_returns_empty_records_not_an_error(monkeypatch):
    """An employee with no leave records in range must come back as an
    empty (not missing/error) result -- the honest "no leave found" answer,
    distinct from an authorization or retrieval failure."""
    async def _bulk_calendar(employee_nos, start_date, end_date, token=None):
        return {"category": "SUCCESS", "entries": []}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_team_leave_calendar", _bulk_calendar)

    result = await tool_calling_tools.get_leave_calendar(
        caller=EMPLOYEE, token="tok", start_date="2026-09-01", end_date="2026-09-30",
    )

    assert result["category"] == "SUCCESS"
    assert result["records"] == []


@pytest.mark.asyncio
async def test_get_team_leave_calendar_covers_the_full_reporting_tree(monkeypatch):
    """Sourced from get_team_directory(manager_no=self) now, not get_reporting_hierarchy's direct_reports --
    covers the caller's FULL reporting hierarchy (any depth), not just direct reports."""
    class _Result:
        data = {"entries": [{"employee_id": "WMI901", "name": "Direct Report"}, {"employee_id": "WMI902", "name": "Indirect Report"}]}

    async def _call_tool(name, params):
        assert name == "get_team_directory"
        assert params == {"manager_no": "WMI839"}
        return _Result()

    seen = {}

    async def _get_calendar(employee_nos, start_date, end_date, token=None):
        seen["employee_nos"] = employee_nos
        seen["dates"] = (start_date, end_date)
        return {"category": "SUCCESS", "entries": []}

    monkeypatch.setattr("app.agents.shared.mcp_client.call_tool", _call_tool)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_team_leave_calendar", _get_calendar)

    await tool_calling_tools.get_team_leave_calendar(caller=MANAGER, token="tok")

    assert seen["employee_nos"] == ["WMI901", "WMI902"]
    assert seen["dates"][0] < seen["dates"][1]  # defaulted to a real forward-looking range


@pytest.mark.asyncio
async def test_get_team_leave_calendar_passes_explicit_dates_through(monkeypatch):
    class _Result:
        data = {"entries": []}

    async def _call_tool(name, params):
        return _Result()

    seen = {}

    async def _get_calendar(employee_nos, start_date, end_date, token=None):
        seen["dates"] = (start_date, end_date)
        return {"category": "SUCCESS", "entries": []}

    monkeypatch.setattr("app.agents.shared.mcp_client.call_tool", _call_tool)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_team_leave_calendar", _get_calendar)

    await tool_calling_tools.get_team_leave_calendar(
        caller=MANAGER, token="tok", start_date="2026-08-01", end_date="2026-08-31",
    )

    assert seen["dates"] == ("2026-08-01", "2026-08-31")


@pytest.mark.asyncio
async def test_hod_denied_department_leave_calendar_even_for_their_own_department(monkeypatch):
    """This used to be ALLOWED (department scope covered the HOD's own department) -- now denied, since
    get_department_ leave_calendar is HR/executive only."""
    called = {"n": 0}

    async def _call_tool(name, params):
        called["n"] += 1
        return None

    monkeypatch.setattr("app.agents.shared.mcp_client.call_tool", _call_tool)

    result = await tool_calling_tools.get_department_leave_calendar(
        caller=HOD, token="tok", department="Software Development",
    )

    assert called["n"] == 0
    assert "not authorized" in result["error"]


@pytest.mark.asyncio
async def test_department_leave_calendar_surfaces_a_truncated_directory_honestly(monkeypatch):
    """Live failure -- a company-wide leave answer claimed "all 335 employees checked" when the underlying
    get_team_directory result was capped well below that. covered_count/total_count must reflect the TRUE gap,
    not silently claim."""
    async def _call_tool(name, params):
        class _Result:
            # Directory capped at 2 of a true 335 -- exactly the shape a
            # _MAX_LIMIT-capped org-wide get_team_directory call produces.
            data = {
                "entries": [{"employee_id": "WMI901", "name": "Kavin D"}, {"employee_id": "WMI902", "name": "Someone"}],
                "total_count": 335,
            }
        return _Result()

    async def _get_calendar(employee_nos, start_date, end_date, token=None):
        assert employee_nos == ["WMI901", "WMI902"]
        return {"category": "SUCCESS", "entries": [
            {"employee_no": "WMI901", "leave_records": []},
            {"employee_no": "WMI902", "leave_records": []},
        ]}

    monkeypatch.setattr("app.agents.shared.mcp_client.call_tool", _call_tool)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_team_leave_calendar", _get_calendar)

    result = await tool_calling_tools.get_department_leave_calendar(caller=HR, token="tok")

    assert result["category"] == "SUCCESS"
    assert result["covered_count"] == 2
    assert result["total_count"] == 335  # honest gap, never silently equal to covered_count


@pytest.mark.asyncio
async def test_hod_denied_a_different_departments_leave_calendar(monkeypatch):
    called = {"n": 0}

    async def _call_tool(name, params):
        called["n"] += 1
        return None

    monkeypatch.setattr("app.agents.shared.mcp_client.call_tool", _call_tool)

    result = await tool_calling_tools.get_department_leave_calendar(
        caller=HOD, token="tok", department="Finance",
    )

    assert called["n"] == 0
    assert "not authorized" in result["error"]


@pytest.mark.asyncio
async def test_executive_gets_org_wide_leave_calendar_when_no_department_named(monkeypatch):
    async def _call_tool(name, params):
        assert params == {"department": None}
        class _Result:
            data = {"entries": [{"employee_id": "WMI901", "name": "Kavin D"}]}
        return _Result()

    async def _get_calendar(employee_nos, start_date, end_date, token=None):
        return {"category": "SUCCESS", "entries": []}

    monkeypatch.setattr("app.agents.shared.mcp_client.call_tool", _call_tool)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_team_leave_calendar", _get_calendar)

    result = await tool_calling_tools.get_department_leave_calendar(caller=EXECUTIVE, token="tok", department=None)

    assert result["category"] == "SUCCESS"
    assert result["department"] is None


@pytest.mark.asyncio
async def test_manager_denied_department_leave_calendar(monkeypatch):
    called = {"n": 0}

    async def _call_tool(name, params):
        called["n"] += 1
        return None

    monkeypatch.setattr("app.agents.shared.mcp_client.call_tool", _call_tool)

    result = await tool_calling_tools.get_department_leave_calendar(
        caller=MANAGER, token="tok", department="Software Development",
    )

    assert called["n"] == 0
    assert "not authorized" in result["error"]


@pytest.mark.asyncio
async def test_get_department_leave_calendar_catches_mcp_timeout_not_just_tool_error(monkeypatch):
    """Own copy of attendance/test_attendance_agent_tools.py's identical regression guard: a genuine MCP-layer
    timeout on the cross-domain get_team_directory call raises McpError, not ToolError."""
    from mcp.shared.exceptions import ErrorData

    async def _call_tool(name, params):
        raise McpError(ErrorData(code=-1, message="Timed out while waiting for response to ClientRequest."))

    monkeypatch.setattr("app.agents.shared.mcp_client.call_tool", _call_tool)

    result = await tool_calling_tools.get_department_leave_calendar(
        caller=EXECUTIVE, token="tok", department="Engineering",
    )

    assert "error" in result
    assert "unavailable" in result["error"]
    assert "not authorized" not in result["error"]


@pytest.mark.asyncio
async def test_get_department_leave_calendar_fails_fast_on_a_slow_directory_call(monkeypatch):
    """A get_team_directory call that hangs past the bounded per-call timeout must fail immediately at that
    bound, not wait for the shared MCP client's own much longer ceiling."""
    monkeypatch.setattr(teams, "DEPARTMENT_TIMEOUT_SECONDS", 0.05)

    async def _hangs_forever(name, params):
        await asyncio.sleep(10)

    monkeypatch.setattr("app.agents.shared.mcp_client.call_tool", _hangs_forever)

    started = asyncio.get_event_loop().time()
    result = await tool_calling_tools.get_department_leave_calendar(
        caller=EXECUTIVE, token="tok", department="Engineering",
    )
    elapsed = asyncio.get_event_loop().time() - started

    assert elapsed < 1.0
    assert "error" in result
    assert "unavailable" in result["error"]


@pytest.mark.asyncio
async def test_get_department_leave_calendar_fails_fast_on_a_slow_bulk_call(monkeypatch):
    """Same bounded-timeout protection on the SECOND downstream call (the
    bulk get_team_leave_calendar fetch)."""
    monkeypatch.setattr(teams, "DEPARTMENT_TIMEOUT_SECONDS", 0.05)

    async def _call_tool(name, params):
        class _Result:
            data = {"entries": [{"employee_id": "WMI901", "name": "Kavin D"}]}
        return _Result()

    async def _hangs_forever(employee_nos, start_date, end_date, token=None):
        await asyncio.sleep(10)

    monkeypatch.setattr("app.agents.shared.mcp_client.call_tool", _call_tool)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_team_leave_calendar", _hangs_forever)

    started = asyncio.get_event_loop().time()
    result = await tool_calling_tools.get_department_leave_calendar(
        caller=EXECUTIVE, token="tok", department="Engineering",
    )
    elapsed = asyncio.get_event_loop().time() - started

    assert elapsed < 1.0
    assert "error" in result
    assert "unavailable" in result["error"]


# Leave `reason` field self-only protection.

def _mock_hierarchy_and_authorize_allowed(monkeypatch, caller_id_in_chain):
    """Shared setup for the manager/HOD "viewing a report" tests below -- a minimal, always-allowed
    hierarchy/authorize pair, since these tests are about FIELD stripping, not the RBAC decision itself."""
    async def _get_bulk_hierarchy_context(employee_nos, token=None):
        return {"results": {en.upper(): {
            "target_department": "Software Development", "target_cost_centre": None,
            "manager_chain": [caller_id_in_chain],
        } for en in employee_nos}}

    async def _authorize(target, hierarchy, token):
        return {"allowed": True}

    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _get_bulk_hierarchy_context)
    monkeypatch.setattr(access, "authorize", _authorize)


@pytest.mark.asyncio
async def test_get_leave_history_keeps_reason_for_self(monkeypatch):
    async def _get_leave_history(employee_no, token=None):
        return {"category": "SUCCESS", "history": [
            {"leave_type": "Sick Leave", "days": 1, "status": "availed", "reason": "Not feeling well"},
        ]}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_leave_history", _get_leave_history)

    result = await tool_calling_tools.get_leave_history(caller=EMPLOYEE, token="tok")

    assert result["history"][0]["reason"] == "Not feeling well"


@pytest.mark.asyncio
@pytest.mark.parametrize("caller", [MANAGER, HOD, HR, EXECUTIVE])
async def test_get_leave_history_strips_reason_for_non_self_viewers(monkeypatch, caller):
    """Manager/HOD viewing a real report, and HR/executive viewing any
    employee (org-wide, no hierarchy needed) -- reason must never reach
    any of them for someone else's record."""
    _mock_hierarchy_and_authorize_allowed(monkeypatch, caller["employee_id"])

    async def _get_leave_history(employee_no, token=None):
        return {"category": "SUCCESS", "history": [
            {"leave_type": "Sick Leave", "days": 3, "status": "availed",
             "reason": "Recovering leg injury after the accident"},
        ]}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_leave_history", _get_leave_history)

    result = await tool_calling_tools.get_leave_history(caller=caller, token="tok", employee_no="WMI901")

    assert "reason" not in result["history"][0]
    assert result["history"][0]["leave_type"] == "Sick Leave"  # non-sensitive fields untouched


@pytest.mark.asyncio
async def test_get_leave_calendar_strips_reason_for_non_self(monkeypatch):
    _mock_hierarchy_and_authorize_allowed(monkeypatch, MANAGER["employee_id"])

    async def _get_team_leave_calendar(employee_nos, start_date, end_date, token=None):
        return {"category": "SUCCESS", "entries": [
            {"employee_no": "WMI905", "leave_records": [
                {"leave_type": "Casual Leave", "days": 1, "reason": "Family event"},
            ]},
        ]}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_team_leave_calendar", _get_team_leave_calendar)

    result = await tool_calling_tools.get_leave_calendar(
        caller=MANAGER, token="tok", start_date="2026-01-01", end_date="2026-01-31", employee_no="WMI905",
    )

    assert "reason" not in result["records"][0]
    assert result["records"][0]["leave_type"] == "Casual Leave"


@pytest.mark.asyncio
async def test_get_team_leave_calendar_strips_reason_from_every_report(monkeypatch):
    """A manager's own reports -- never the manager's own row (get_team_
    leave_calendar sources from the caller's OWN reports, per its own
    docstring) -- so every entry must be stripped."""
    async def _call_tool(name, params):
        class _Result:
            data = {"entries": [
                {"employee_id": "WMI901", "name": "Report One"},
                {"employee_id": "WMI902", "name": "Report Two"},
            ]}
        return _Result()

    async def _get_team_leave_calendar(employee_nos, start_date, end_date, token=None):
        return {"category": "SUCCESS", "entries": [
            {"employee_no": "WMI901", "leave_records": [{"leave_type": "Sick Leave", "reason": "Flu"}]},
            {"employee_no": "WMI902", "leave_records": [{"leave_type": "Casual Leave", "reason": "Trip"}]},
        ]}

    monkeypatch.setattr("app.agents.shared.mcp_client.call_tool", _call_tool)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_team_leave_calendar", _get_team_leave_calendar)

    result = await tool_calling_tools.get_team_leave_calendar(caller=MANAGER, token="tok")

    for entry in result["entries"]:
        assert all("reason" not in r for r in entry["leave_records"])
        assert entry["leave_records"][0]["leave_type"] in ("Sick Leave", "Casual Leave")


@pytest.mark.asyncio
async def test_get_department_leave_calendar_keeps_reason_only_for_callers_own_row(monkeypatch):
    """The one case where the caller's own row can legitimately appear
    mixed in with others' -- an HR/executive's own department query. Their
    own row must keep `reason`; every other row must not."""
    async def _call_tool(name, params):
        class _Result:
            data = {"entries": [
                {"employee_id": "HR1", "name": "The Caller"},
                {"employee_id": "WMI905", "name": "Someone Else"},
            ], "total_count": 2}
        return _Result()

    async def _get_team_leave_calendar(employee_nos, start_date, end_date, token=None):
        return {"category": "SUCCESS", "entries": [
            {"employee_no": "HR1", "leave_records": [{"leave_type": "Casual Leave", "reason": "My own reason"}]},
            {"employee_no": "WMI905", "leave_records": [{"leave_type": "Sick Leave", "reason": "Their reason"}]},
        ]}

    monkeypatch.setattr("app.agents.shared.mcp_client.call_tool", _call_tool)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_team_leave_calendar", _get_team_leave_calendar)

    result = await tool_calling_tools.get_department_leave_calendar(
        caller=HR, token="tok", department="Human Resources",
    )

    by_owner = {e["employee_no"]: e for e in result["entries"]}
    assert by_owner["HR1"]["leave_records"][0]["reason"] == "My own reason"
    assert "reason" not in by_owner["WMI905"]["leave_records"][0]
