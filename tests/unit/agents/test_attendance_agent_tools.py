"""Attendance Agent tool_calling_tools.py -- RBAC and self-service-scoping
tests, mirroring test_leave_agent_tools.py's conventions exactly (own,
independent test module for an own, independent agent implementation)."""
import asyncio

import pytest
from fastmcp.exceptions import McpError

from agentservice.app.agents.attendance import tool_calling_tools
from security.keycloak_integration.authorization import is_target_in_scope
from app.agents.shared import access, teams

EMPLOYEE = {"employee_id": "WMI901", "role": "employee", "department": "Software Development"}
MANAGER = {"employee_id": "WMI839", "role": "manager", "department": "Software Development"}
HOD = {"employee_id": "HOD1", "role": "hod", "department": "Software Development"}
HR = {"employee_id": "HR1", "role": "hr", "department": "Human Resources"}
EXECUTIVE = {"employee_id": "EXEC1", "role": "executive", "department": "Executive Leadership"}


def _authorize_via_real_scope_check(caller):
    """Drives the REAL is_target_in_scope() -- the single authoritative RBAC decision function -- instead of a
    hand-rolled reimplementation, so a regression there is caught here too, not just in
    tests/unit/authorization/test_scope.py."""
    async def _authorize(target, hierarchy_context, token):
        claims = {"role": caller["role"], "employee_id": caller["employee_id"], "department": caller["department"]}
        return {"allowed": is_target_in_scope(claims, target, hierarchy_context)}
    return _authorize


def test_search_employees_is_not_an_attendance_capability():
    """A narrow search_employees copy was briefly added here, then removed per explicit architectural direction."""
    from agentservice.app.agents.attendance import tools as raw_tools

    assert "search_employees" not in set(dir(tool_calling_tools))
    assert "search_employees" not in set(dir(raw_tools))


@pytest.mark.asyncio
async def test_hod_can_read_an_indirect_reports_attendance_via_real_scope_check(monkeypatch):
    """HOD scope = own + team ONLY (department scope removed -- see authorization.py's _ROLE_SCOPES docstring)."""
    async def _get_bulk_hierarchy_context(employee_nos, token=None):
        return {"results": {en.upper(): {
            "target_department": "Software Development", "target_cost_centre": None,
            "manager_chain": ["M_DIRECT", "HOD1", "M0"],
        } for en in employee_nos}}

    async def _get_daily(employee_no, date, token=None):
        # check_in carries employee_no here purely so this test can verify
        # WHICH employee's record actually came back -- a real response
        # never puts an employee_no in this field.
        return {"category": "SUCCESS", "record": {"check_in": employee_no}}

    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _get_bulk_hierarchy_context)
    monkeypatch.setattr(access, "authorize", _authorize_via_real_scope_check(HOD))
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_daily_attendance", _get_daily)

    result = await tool_calling_tools.get_daily_attendance(caller=HOD, token="tok", date="2026-08-20", employee_no="WMI901")

    assert result["category"] == "SUCCESS"
    assert result["record"]["check_in"] == "WMI901"


@pytest.mark.asyncio
async def test_hod_cannot_read_a_same_department_non_reports_attendance(monkeypatch):
    """CHANGED 2026-09-16: a target in the HOD's OWN department, but NOT in
    their manager_chain at any depth, is now denied -- the flat
    department-string gap the business-rule change closed."""
    async def _get_bulk_hierarchy_context(employee_nos, token=None):
        return {"results": {en.upper(): {
            "target_department": "Software Development", "target_cost_centre": None,
            "manager_chain": ["SOMEONE_ELSE"],
        } for en in employee_nos}}

    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _get_bulk_hierarchy_context)
    monkeypatch.setattr(access, "authorize", _authorize_via_real_scope_check(HOD))

    result = await tool_calling_tools.get_daily_attendance(caller=HOD, token="tok", date="2026-08-20", employee_no="WMI901")

    assert "error" in result


@pytest.mark.asyncio
async def test_hod_cannot_read_attendance_outside_their_department_and_team(monkeypatch):
    """HOD must NOT have organization-wide access."""
    async def _get_bulk_hierarchy_context(employee_nos, token=None):
        return {"results": {en.upper(): {
            "target_department": "Finance", "target_cost_centre": None, "manager_chain": ["SOMEONE_ELSE"],
        } for en in employee_nos}}

    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _get_bulk_hierarchy_context)
    monkeypatch.setattr(access, "authorize", _authorize_via_real_scope_check(HOD))

    result = await tool_calling_tools.get_daily_attendance(caller=HOD, token="tok", date="2026-08-20", employee_no="E999")

    assert "error" in result
    assert "no records found" in result["error"]


@pytest.mark.asyncio
async def test_manager_cannot_read_a_same_department_non_reportees_attendance(monkeypatch):
    """Manager scope must NOT include "department" -- a same-department
    target who is NOT in the manager's own manager_chain must be denied."""
    async def _get_bulk_hierarchy_context(employee_nos, token=None):
        return {"results": {en.upper(): {
            "target_department": "Software Development", "target_cost_centre": None, "manager_chain": ["SOME_OTHER_MANAGER"],
        } for en in employee_nos}}

    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _get_bulk_hierarchy_context)
    monkeypatch.setattr(access, "authorize", _authorize_via_real_scope_check(MANAGER))

    result = await tool_calling_tools.get_daily_attendance(caller=MANAGER, token="tok", date="2026-08-20", employee_no="E555")

    assert "error" in result


@pytest.mark.asyncio
async def test_executive_can_read_any_employees_attendance(monkeypatch):
    """Executive scope includes organization-wide, same as HR -- guards
    against a hardcoded HR-only check."""
    async def _get_bulk_hierarchy_context(employee_nos, token=None):
        return {"results": {en.upper(): {
            "target_department": "Finance", "target_cost_centre": None, "manager_chain": [],
        } for en in employee_nos}}

    async def _get_daily(employee_no, date, token=None):
        return {"category": "SUCCESS", "record": {"check_in": employee_no}}

    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _get_bulk_hierarchy_context)
    monkeypatch.setattr(access, "authorize", _authorize_via_real_scope_check(EXECUTIVE))
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_daily_attendance", _get_daily)

    result = await tool_calling_tools.get_daily_attendance(caller=EXECUTIVE, token="tok", date="2026-08-20", employee_no="E999")

    assert result["category"] == "SUCCESS"
    assert result["record"]["check_in"] == "E999"


@pytest.mark.asyncio
async def test_get_daily_attendance_always_uses_callers_own_id(monkeypatch):
    seen = {}

    async def _get_daily(employee_no, date, token=None):
        seen["employee_no"] = employee_no
        return {"category": "SUCCESS", "record": {}}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_daily_attendance", _get_daily)

    await tool_calling_tools.get_daily_attendance(caller=EMPLOYEE, token="tok", date="2026-08-20")

    assert seen["employee_no"] == "WMI901"


@pytest.mark.asyncio
async def test_submit_regularization_always_targets_caller_self(monkeypatch):
    seen = {}

    async def _submit(employee_no, date, check_in, check_out, reason, confirmation_token, token=None):
        seen["employee_no"] = employee_no
        return {"category": "SUCCESS", "request": {"id": 1}}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "submit_regularization_request", _submit)

    await tool_calling_tools.submit_regularization_request(
        caller=EMPLOYEE, token="tok", date="2026-08-19", check_in="09:00",
        check_out="18:00", reason="forgot to punch", confirmation_token="abc123",
    )

    assert seen["employee_no"] == "WMI901"


@pytest.mark.asyncio
async def test_approve_denied_when_not_in_managers_chain(monkeypatch):
    async def _get_request(request_id, token=None):
        return {"category": "SUCCESS", "request": {"id": 5, "employee_no": "WMI901", "status": "PENDING"}}

    async def _get_bulk_hierarchy_context(employee_nos, token=None):
        return {"results": {en.upper(): {
            "target_department": "Software Development", "target_cost_centre": None, "manager_chain": ["SOMEONE_ELSE"],
        } for en in employee_nos}}

    async def _authorize(target, hierarchy, token):
        return {"allowed": "WMI839" in (hierarchy or {}).get("manager_chain", [])}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_regularization_request", _get_request)
    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _get_bulk_hierarchy_context)
    monkeypatch.setattr(access, "authorize", _authorize)

    result = await tool_calling_tools.approve_regularization_request(caller=MANAGER, token="tok", request_id=5)

    assert "error" in result
    assert "no regularization request found" in result["error"]


@pytest.mark.asyncio
async def test_approve_allowed_when_in_managers_chain(monkeypatch):
    async def _get_request(request_id, token=None):
        return {"category": "SUCCESS", "request": {"id": 5, "employee_no": "WMI901", "status": "PENDING"}}

    async def _get_bulk_hierarchy_context(employee_nos, token=None):
        return {"results": {en.upper(): {
            "target_department": "Software Development", "target_cost_centre": None, "manager_chain": ["WMI839"],
        } for en in employee_nos}}

    async def _authorize(target, hierarchy, token):
        return {"allowed": "WMI839" in (hierarchy or {}).get("manager_chain", [])}

    async def _approve(approver_employee_no, request_id, token=None):
        return {"category": "SUCCESS", "request": {"id": 5, "status": "APPROVED"}}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_regularization_request", _get_request)
    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _get_bulk_hierarchy_context)
    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "approve_regularization_request", _approve)

    result = await tool_calling_tools.approve_regularization_request(caller=MANAGER, token="tok", request_id=5)

    assert result["category"] == "SUCCESS"


@pytest.mark.asyncio
async def test_approve_org_wide_role_skips_hierarchy_lookup(monkeypatch):
    calls = []

    async def _get_request(request_id, token=None):
        return {"category": "SUCCESS", "request": {"id": 5, "employee_no": "WMI901", "status": "PENDING"}}

    async def _get_bulk_hierarchy_context(employee_nos, token=None):
        calls.extend(employee_nos)
        return {"results": {}}

    async def _approve(approver_employee_no, request_id, token=None):
        return {"category": "SUCCESS", "request": {"id": 5, "status": "APPROVED"}}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_regularization_request", _get_request)
    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _get_bulk_hierarchy_context)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "approve_regularization_request", _approve)

    result = await tool_calling_tools.approve_regularization_request(caller=HR, token="tok", request_id=5)

    assert calls == []
    assert result["category"] == "SUCCESS"


@pytest.mark.asyncio
async def test_cannot_approve_own_request(monkeypatch):
    async def _get_request(request_id, token=None):
        return {"category": "SUCCESS", "request": {"id": 5, "employee_no": "WMI839", "status": "PENDING"}}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_regularization_request", _get_request)

    result = await tool_calling_tools.approve_regularization_request(caller=MANAGER, token="tok", request_id=5)

    assert "error" in result
    assert "own regularization request" in result["error"]


@pytest.mark.asyncio
async def test_hod_denied_department_attendance_summary_even_for_their_own_department(monkeypatch):
    """This used to be ALLOWED (department scope covered the HOD's own department) -- now denied, since
    get_department_attendance_summary is HR/executive only."""
    called = {"n": 0}

    async def _call_tool(name, params):
        called["n"] += 1
        return None

    monkeypatch.setattr("app.agents.shared.mcp_client.call_tool", _call_tool)

    result = await tool_calling_tools.get_department_attendance_summary(
        caller=HOD, token="tok", date="2026-08-20", department="Software Development",
    )

    assert called["n"] == 0
    assert "not authorized" in result["error"]


@pytest.mark.asyncio
async def test_department_attendance_summary_surfaces_a_truncated_directory_honestly(monkeypatch):
    """Live failure (leave domain, same pattern applies here) -- an org-wide attendance answer must never claim
    full coverage when the underlying get_team_directory result was capped. covered_count/ total_count must
    reflect the TRUE gap."""
    async def _call_tool(name, params):
        class _Result:
            data = {
                "entries": [{"employee_id": "WMI901", "name": "Kavin D"}, {"employee_id": "WMI902", "name": "Someone"}],
                "total_count": 335,
            }
        return _Result()

    async def _get_team(employee_nos, date, token=None):
        assert employee_nos == ["WMI901", "WMI902"]
        return {"category": "SUCCESS", "date": date, "summary": {"present": 2}, "entries": [
            {"employee_no": "WMI901", "status": "present"}, {"employee_no": "WMI902", "status": "present"},
        ]}

    monkeypatch.setattr("app.agents.shared.mcp_client.call_tool", _call_tool)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_team_attendance", _get_team)

    result = await tool_calling_tools.get_department_attendance_summary(caller=HR, token="tok", date="2026-08-20")

    assert result["category"] == "SUCCESS"
    assert result["covered_count"] == 2
    assert result["total_count"] == 335  # honest gap, never silently equal to covered_count


@pytest.mark.asyncio
async def test_hod_denied_a_different_departments_attendance_summary(monkeypatch):
    called = {"n": 0}

    async def _call_tool(name, params):
        called["n"] += 1
        return None

    monkeypatch.setattr("app.agents.shared.mcp_client.call_tool", _call_tool)

    result = await tool_calling_tools.get_department_attendance_summary(
        caller=HOD, token="tok", date="2026-08-20", department="Finance",
    )

    assert called["n"] == 0
    assert "not authorized" in result["error"]


@pytest.mark.asyncio
async def test_executive_gets_org_wide_attendance_summary_when_no_department_named(monkeypatch):
    async def _call_tool(name, params):
        assert params == {"department": None}
        class _Result:
            data = {"entries": [{"employee_id": "WMI901", "name": "Kavin D"}, {"employee_id": "WMI699", "name": "Bhaskara Narayana Prakash"}]}
        return _Result()

    async def _get_team(employee_nos, date, token=None):
        assert set(employee_nos) == {"WMI901", "WMI699"}
        return {"category": "SUCCESS", "date": date, "summary": {"present": 2}, "entries": []}

    monkeypatch.setattr("app.agents.shared.mcp_client.call_tool", _call_tool)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_team_attendance", _get_team)

    result = await tool_calling_tools.get_department_attendance_summary(
        caller=EXECUTIVE, token="tok", date="2026-08-20", department=None,
    )

    assert result["category"] == "SUCCESS"
    assert result["department"] is None


@pytest.mark.asyncio
async def test_manager_denied_department_attendance_summary(monkeypatch):
    """Manager's cross-employee attendance path stays get_team_attendance
    (own direct reports) only -- this new department-scoped tool must not
    become a manager-role bypass around that existing restriction."""
    called = {"n": 0}

    async def _call_tool(name, params):
        called["n"] += 1
        return None

    monkeypatch.setattr("app.agents.shared.mcp_client.call_tool", _call_tool)

    result = await tool_calling_tools.get_department_attendance_summary(
        caller=MANAGER, token="tok", date="2026-08-20", department="Software Development",
    )

    assert called["n"] == 0
    assert "not authorized" in result["error"]


@pytest.mark.asyncio
async def test_get_department_attendance_summary_catches_mcp_timeout_not_just_tool_error(monkeypatch):
    """Regression guard for the routing-audit fix: a genuine MCP-layer timeout on the cross-domain
    get_team_directory call raises McpError, not ToolError."""
    from mcp.shared.exceptions import ErrorData

    async def _call_tool(name, params):
        raise McpError(ErrorData(code=-1, message="Timed out while waiting for response to ClientRequest."))

    monkeypatch.setattr("app.agents.shared.mcp_client.call_tool", _call_tool)

    result = await tool_calling_tools.get_department_attendance_summary(
        caller=EXECUTIVE, token="tok", date="2026-09-13", department="Engineering",
    )

    assert "error" in result
    assert "unavailable" in result["error"]
    assert "not authorized" not in result["error"]


@pytest.mark.asyncio
async def test_get_department_attendance_summary_fails_fast_on_a_slow_directory_call(monkeypatch):
    """A get_team_directory call that hangs past the bounded per-call timeout must fail immediately at that
    bound, not wait for the shared MCP client's own much longer ceiling -- confirmed live 2026-09-13."""
    monkeypatch.setattr(teams, "DEPARTMENT_TIMEOUT_SECONDS", 0.05)

    async def _hangs_forever(name, params):
        await asyncio.sleep(10)

    monkeypatch.setattr("app.agents.shared.mcp_client.call_tool", _hangs_forever)

    started = asyncio.get_event_loop().time()
    result = await tool_calling_tools.get_department_attendance_summary(
        caller=EXECUTIVE, token="tok", date="2026-09-13", department="Engineering",
    )
    elapsed = asyncio.get_event_loop().time() - started

    assert elapsed < 1.0  # bounded at ~0.05s, not the real 30s/60s ceiling
    assert "error" in result
    assert "unavailable" in result["error"]


@pytest.mark.asyncio
async def test_get_department_attendance_summary_fails_fast_on_a_slow_bulk_attendance_call(monkeypatch):
    """Same bounded-timeout protection on the SECOND downstream call (the bulk get_team_attendance fetch)."""
    monkeypatch.setattr(teams, "DEPARTMENT_TIMEOUT_SECONDS", 0.05)

    async def _call_tool(name, params):
        class _Result:
            data = {"entries": [{"employee_id": "WMI901", "name": "Kavin D"}]}
        return _Result()

    async def _hangs_forever(employee_nos, date, token=None):
        await asyncio.sleep(10)

    monkeypatch.setattr("app.agents.shared.mcp_client.call_tool", _call_tool)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_team_attendance", _hangs_forever)

    started = asyncio.get_event_loop().time()
    result = await tool_calling_tools.get_department_attendance_summary(
        caller=EXECUTIVE, token="tok", date="2026-09-13", department="Engineering",
    )
    elapsed = asyncio.get_event_loop().time() - started

    assert elapsed < 1.0
    assert "error" in result
    assert "unavailable" in result["error"]


@pytest.mark.asyncio
async def test_get_department_attendance_summary_still_succeeds_within_bound(monkeypatch):
    """The bounded timeout must not break the happy path -- a call that
    completes comfortably within the bound still succeeds normally."""
    async def _call_tool(name, params):
        class _Result:
            data = {"entries": [{"employee_id": "WMI901", "name": "Kavin D"}]}
        return _Result()

    async def _get_team(employee_nos, date, token=None):
        return {"category": "SUCCESS", "date": date, "summary": {"present": 1}, "entries": []}

    monkeypatch.setattr("app.agents.shared.mcp_client.call_tool", _call_tool)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_team_attendance", _get_team)

    result = await tool_calling_tools.get_department_attendance_summary(
        caller=EXECUTIVE, token="tok", date="2026-09-13", department="Engineering",
    )

    assert result["category"] == "SUCCESS"
    assert result["summary"] == {"present": 1}


@pytest.mark.asyncio
async def test_get_team_attendance_covers_the_full_reporting_tree(monkeypatch):
    """Sourced from get_team_directory(manager_no=self) now, not get_reporting_hierarchy's direct_reports --
    covers the caller's FULL reporting hierarchy (any depth), not just direct reports."""
    class _Result:
        data = {"entries": [{"employee_id": "WMI901", "name": "Direct Report"}, {"employee_id": "WMI902", "name": "Indirect Report"}]}

    async def _call_tool(name, params):
        assert name == "get_team_directory"
        assert params == {"manager_no": "WMI839"}
        return _Result()

    seen = {}

    async def _get_team(employee_nos, date, token=None):
        seen["employee_nos"] = employee_nos
        return {"category": "SUCCESS", "entries": []}

    monkeypatch.setattr("app.agents.shared.mcp_client.call_tool", _call_tool)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_team_attendance", _get_team)

    await tool_calling_tools.get_team_attendance(caller=MANAGER, token="tok", date="2026-08-20")

    assert seen["employee_nos"] == ["WMI901", "WMI902"]


# get_team_attendance_summary.

@pytest.mark.asyncio
async def test_get_team_attendance_summary_covers_the_full_reporting_tree(monkeypatch):
    class _Result:
        data = {"entries": [{"employee_id": "WMI901", "name": "Direct Report"}, {"employee_id": "WMI902", "name": "Indirect Report"}]}

    async def _call_tool(name, params):
        assert name == "get_team_directory"
        assert params == {"manager_no": "WMI839"}
        return _Result()

    seen = {}

    async def _get_summary(employee_nos, start_date, end_date, token=None):
        seen["args"] = (employee_nos, start_date, end_date)
        return {
            "category": "SUCCESS", "start_date": start_date, "end_date": end_date,
            "authorized_team_size": len(employee_nos), "employees_with_records": 0,
            "employees_missing_records": [], "status_totals": {}, "average_working_hours": None,
            "average_working_hours_basis_days": 0, "shift_counts": [], "days_without_shift_data": 0,
            "employees": [], "note": "note",
        }

    monkeypatch.setattr("app.agents.shared.mcp_client.call_tool", _call_tool)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_team_attendance_summary", _get_summary)

    await tool_calling_tools.get_team_attendance_summary(
        caller=MANAGER, token="tok", start_date="2026-01-01", end_date="2026-09-30",
    )

    assert seen["args"] == (["WMI901", "WMI902"], "2026-01-01", "2026-09-30")


@pytest.mark.asyncio
async def test_get_team_attendance_summary_attaches_employee_names(monkeypatch):
    class _Result:
        data = {"entries": [{"employee_id": "WMI901", "name": "Rahul K"}]}

    async def _call_tool(name, params):
        return _Result()

    async def _get_summary(employee_nos, start_date, end_date, token=None):
        return {
            "category": "SUCCESS", "start_date": start_date, "end_date": end_date,
            "authorized_team_size": 1, "employees_with_records": 1, "employees_missing_records": [],
            "status_totals": {"present": 1}, "average_working_hours": 9.0, "average_working_hours_basis_days": 1,
            "shift_counts": [], "days_without_shift_data": 0,
            "employees": [{"employee_no": "WMI901", "records_found": 1, "expected_days": 1,
                           "status_counts": {"present": 1}, "average_working_hours": 9.0, "shifts": []}],
            "note": "note",
        }

    monkeypatch.setattr("app.agents.shared.mcp_client.call_tool", _call_tool)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_team_attendance_summary", _get_summary)

    result = await tool_calling_tools.get_team_attendance_summary(
        caller=MANAGER, token="tok", start_date="2026-08-01", end_date="2026-08-31",
    )

    assert result["employees"][0]["name"] == "Rahul K"


@pytest.mark.asyncio
async def test_get_team_attendance_summary_projects_only_the_intended_fields(monkeypatch):
    class _Result:
        data = {"entries": [{"employee_id": "WMI901", "name": "Rahul K"}]}

    async def _call_tool(name, params):
        return _Result()

    async def _get_summary(employee_nos, start_date, end_date, token=None):
        return {
            "category": "SUCCESS", "start_date": start_date, "end_date": end_date,
            "authorized_team_size": 1, "employees_with_records": 1, "employees_missing_records": [],
            "status_totals": {"present": 1}, "average_working_hours": 9.0, "average_working_hours_basis_days": 1,
            "shift_counts": [{"shift_name": "General", "shift_code": None, "days": 1}], "days_without_shift_data": 0,
            "employees": [{
                "employee_no": "WMI901", "records_found": 1, "expected_days": 1,
                "status_counts": {"present": 1}, "average_working_hours": 9.0, "shifts": ["General"],
                "unexpected_raw_field": "should never reach the LLM",
            }],
            "note": "note", "unexpected_top_level_field": "should never reach the LLM",
        }

    monkeypatch.setattr("app.agents.shared.mcp_client.call_tool", _call_tool)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_team_attendance_summary", _get_summary)

    result = await tool_calling_tools.get_team_attendance_summary(
        caller=MANAGER, token="tok", start_date="2026-08-01", end_date="2026-08-31",
    )

    assert "unexpected_top_level_field" not in result
    assert "unexpected_raw_field" not in result["employees"][0]
    assert result["status_totals"] == {"present": 1}
    assert result["shift_counts"] == [{"shift_name": "General", "shift_code": None, "days": 1}]


@pytest.mark.asyncio
async def test_get_team_attendance_summary_directory_failure_is_a_clear_unavailable_message(monkeypatch):
    from fastmcp.exceptions import ToolError

    async def _call_tool(name, params):
        raise ToolError("boom")

    monkeypatch.setattr("app.agents.shared.mcp_client.call_tool", _call_tool)

    result = await tool_calling_tools.get_team_attendance_summary(
        caller=MANAGER, token="tok", start_date="2026-08-01", end_date="2026-08-31",
    )

    assert result == {"error": "team attendance summary is currently unavailable"}


@pytest.mark.asyncio
async def test_get_team_attendance_summary_mcp_failure_is_a_clear_unavailable_message(monkeypatch):
    class _Result:
        data = {"entries": [{"employee_id": "WMI901", "name": "Rahul K"}]}

    async def _call_tool(name, params):
        return _Result()

    async def _get_summary(employee_nos, start_date, end_date, token=None):
        raise tool_calling_tools.MCPServiceError("boom")

    monkeypatch.setattr("app.agents.shared.mcp_client.call_tool", _call_tool)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_team_attendance_summary", _get_summary)

    result = await tool_calling_tools.get_team_attendance_summary(
        caller=MANAGER, token="tok", start_date="2026-08-01", end_date="2026-08-31",
    )

    assert result == {"error": "team attendance summary is currently unavailable"}


@pytest.mark.asyncio
async def test_get_team_attendance_summary_error_result_passes_through_unchanged(monkeypatch):
    class _Result:
        data = {"entries": []}

    async def _call_tool(name, params):
        return _Result()

    async def _get_summary(employee_nos, start_date, end_date, token=None):
        return {"category": "NOT_FOUND", "error": "something went wrong"}

    monkeypatch.setattr("app.agents.shared.mcp_client.call_tool", _call_tool)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_team_attendance_summary", _get_summary)

    result = await tool_calling_tools.get_team_attendance_summary(
        caller=MANAGER, token="tok", start_date="2026-08-01", end_date="2026-08-31",
    )

    assert result == {"category": "NOT_FOUND", "error": "something went wrong"}


def test_get_team_attendance_summary_registered_in_schema_and_dispatch():
    from app.agents.attendance import agent

    schema_names = {s["function"]["name"] for s in agent._TOOL_SCHEMAS}
    assert "get_team_attendance_summary" in schema_names
    assert "get_team_attendance_summary" in agent._build_tool_functions()


# Explicit field-level response projection. Confirmed: mcpservice already builds narrow, explicit dicts for
# every tool -- no live over-exposure was found.

@pytest.mark.asyncio
async def test_get_daily_attendance_projects_only_the_intended_record_fields(monkeypatch):
    async def _get_daily(employee_no, date, token=None):
        return {"category": "SUCCESS", "record": {
            "date": date, "status": "present", "check_in": "09:00", "check_out": "18:00",
            "work_hours": 9.0, "unexpected_raw_field": "should never reach the LLM",
        }}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_daily_attendance", _get_daily)

    result = await tool_calling_tools.get_daily_attendance(caller=EMPLOYEE, token="tok", date="2026-08-20")

    assert result["record"] == {
        "date": "2026-08-20", "status": "present", "check_in": "09:00", "check_out": "18:00", "work_hours": 9.0,
    }
    assert "unexpected_raw_field" not in result["record"]


@pytest.mark.asyncio
async def test_get_attendance_status_projects_only_date_and_status(monkeypatch):
    async def _get_status(employee_no, date, token=None):
        return {"category": "SUCCESS", "date": date, "status": "present", "check_in": "09:00", "work_hours": 9.0}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_attendance_status", _get_status)

    result = await tool_calling_tools.get_attendance_status(caller=EMPLOYEE, token="tok", date="2026-08-20")

    assert result == {"category": "SUCCESS", "date": "2026-08-20", "status": "present"}
    assert "check_in" not in result
    assert "work_hours" not in result


@pytest.mark.asyncio
async def test_get_swipe_details_projects_only_check_in_and_check_out(monkeypatch):
    async def _get_swipe(employee_no, date, token=None):
        return {"category": "SUCCESS", "date": date, "check_in": "09:00", "check_out": "18:00", "status": "present"}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_swipe_details", _get_swipe)

    result = await tool_calling_tools.get_swipe_details(caller=EMPLOYEE, token="tok", date="2026-08-20")

    assert result == {"category": "SUCCESS", "date": "2026-08-20", "check_in": "09:00", "check_out": "18:00"}
    assert "status" not in result


@pytest.mark.asyncio
async def test_get_monthly_attendance_projects_summary_and_records(monkeypatch):
    async def _get_monthly(employee_no, month, token=None):
        return {
            "category": "SUCCESS",
            "summary": {
                "present_days": 18, "absent_days": 2, "upcoming_days": 0, "missing_punches": 0,
                "unexpected_summary_field": "drop me",
            },
            "records": [{"date": "2026-08-01", "status": "present", "check_in": "09:00", "check_out": "18:00",
                         "work_hours": 9.0, "unexpected_raw_field": "drop me"}],
        }

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_monthly_attendance", _get_monthly)

    result = await tool_calling_tools.get_monthly_attendance(caller=EMPLOYEE, token="tok", month="2026-08")

    assert result["summary"] == {"present_days": 18, "absent_days": 2, "upcoming_days": 0, "missing_punches": 0}
    assert "unexpected_summary_field" not in result["summary"]
    assert result["records"] == [{
        "date": "2026-08-01", "status": "present", "check_in": "09:00", "check_out": "18:00", "work_hours": 9.0,
    }]


@pytest.mark.asyncio
async def test_get_working_hours_projects_only_date_and_working_hours(monkeypatch):
    async def _get_hours(employee_no, start_date, end_date, token=None):
        return {
            "category": "SUCCESS",
            "daily": [{"date": "2026-08-01", "working_hours": 9.0, "unexpected_raw_field": "drop me"}],
            "total_working_hours": 9.0,
        }

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_working_hours", _get_hours)

    result = await tool_calling_tools.get_working_hours(
        caller=EMPLOYEE, token="tok", start_date="2026-08-01", end_date="2026-08-01",
    )

    assert result["daily"] == [{"date": "2026-08-01", "working_hours": 9.0}]
    assert result["total_working_hours"] == 9.0


@pytest.mark.asyncio
async def test_get_attendance_exceptions_projects_only_date_and_details(monkeypatch):
    async def _get_exceptions(employee_no, start_date, end_date, token=None):
        return {"category": "SUCCESS", "exceptions": [
            {"date": "2026-08-01", "details": ["late arrival"], "unexpected_raw_field": "drop me"},
        ]}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_attendance_exceptions", _get_exceptions)

    result = await tool_calling_tools.get_attendance_exceptions(
        caller=EMPLOYEE, token="tok", start_date="2026-08-01", end_date="2026-08-01",
    )

    assert result["exceptions"] == [{"date": "2026-08-01", "details": ["late arrival"]}]


@pytest.mark.asyncio
async def test_get_shift_details_projects_only_the_intended_shift_fields(monkeypatch):
    async def _get_shift(employee_no, date, token=None):
        return {"category": "SUCCESS", "date": date, "shift": {
            "shift_name": "General", "start_time": "09:00", "end_time": "18:00", "unexpected_raw_field": "drop me",
        }}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_shift_details", _get_shift)

    result = await tool_calling_tools.get_shift_details(caller=EMPLOYEE, token="tok", date="2026-08-20")

    assert result["shift"] == {"shift_name": "General", "start_time": "09:00", "end_time": "18:00"}


@pytest.mark.asyncio
async def test_get_attendance_summary_projects_status_days_and_averages(monkeypatch):
    async def _get_summary(employee_no, start_date, end_date, token=None):
        return {
            "category": "SUCCESS", "start_date": start_date, "end_date": end_date,
            "status": [
                {"code": "P", "label": "present", "days": 153, "unexpected_raw_field": "drop me"},
                {"code": "O", "label": "off", "days": 64},
            ],
            "days": {"lateIn": 64, "earlyOut": 1, "exception": 0, "penalty": 0},
            "averages": {"workHours": "09:05", "actualWorkHours": "07:56"},
        }

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_attendance_summary", _get_summary)

    result = await tool_calling_tools.get_attendance_summary(
        caller=EMPLOYEE, token="tok", start_date="2026-01-01", end_date="2026-09-30",
    )

    assert result == {
        "category": "SUCCESS", "start_date": "2026-01-01", "end_date": "2026-09-30",
        "status": [{"code": "P", "label": "present", "days": 153}, {"code": "O", "label": "off", "days": 64}],
        "days": {"lateIn": 64, "earlyOut": 1, "exception": 0, "penalty": 0},
        "averages": {"workHours": "09:05", "actualWorkHours": "07:56"},
    }


@pytest.mark.asyncio
async def test_get_attendance_summary_defaults_to_callers_own_id(monkeypatch):
    seen = {}

    async def _get_summary(employee_no, start_date, end_date, token=None):
        seen["employee_no"] = employee_no
        return {"category": "SUCCESS", "start_date": start_date, "end_date": end_date, "status": [], "days": {}, "averages": {}}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_attendance_summary", _get_summary)

    await tool_calling_tools.get_attendance_summary(caller=EMPLOYEE, token="tok", start_date="2026-01-01", end_date="2026-09-30")

    assert seen["employee_no"] == "WMI901"


@pytest.mark.asyncio
async def test_get_attendance_summary_forwards_the_date_range_for_an_authorized_target(monkeypatch):
    seen = {}

    async def _get_bulk_hierarchy_context(employee_nos, token=None):
        return {"results": {en.upper(): {
            "target_department": "Software Development", "target_cost_centre": None,
            "manager_chain": ["WMI839"],
        } for en in employee_nos}}

    async def _get_summary(employee_no, start_date, end_date, token=None):
        seen["args"] = (employee_no, start_date, end_date)
        return {"category": "SUCCESS", "start_date": start_date, "end_date": end_date, "status": [], "days": {}, "averages": {}}

    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _get_bulk_hierarchy_context)
    monkeypatch.setattr(access, "authorize", _authorize_via_real_scope_check(MANAGER))
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_attendance_summary", _get_summary)

    result = await tool_calling_tools.get_attendance_summary(
        caller=MANAGER, token="tok", start_date="2026-01-01", end_date="2026-12-31", employee_no="WMI901",
    )

    assert result["category"] == "SUCCESS"
    assert seen["args"] == ("WMI901", "2026-01-01", "2026-12-31")


@pytest.mark.asyncio
async def test_get_attendance_summary_denies_an_out_of_scope_target(monkeypatch):
    async def _get_bulk_hierarchy_context(employee_nos, token=None):
        return {"results": {en.upper(): {
            "target_department": "Finance", "target_cost_centre": None, "manager_chain": ["SOMEONE_ELSE"],
        } for en in employee_nos}}

    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _get_bulk_hierarchy_context)
    monkeypatch.setattr(access, "authorize", _authorize_via_real_scope_check(MANAGER))

    result = await tool_calling_tools.get_attendance_summary(
        caller=MANAGER, token="tok", start_date="2026-01-01", end_date="2026-12-31", employee_no="E999",
    )

    assert "error" in result
    assert "no records found" in result["error"]


@pytest.mark.asyncio
async def test_get_attendance_summary_preserves_an_unrecognized_status_code(monkeypatch):
    async def _get_summary(employee_no, start_date, end_date, token=None):
        return {
            "category": "SUCCESS", "start_date": start_date, "end_date": end_date,
            "status": [{"code": "X", "label": None, "days": 2}], "days": {}, "averages": {},
        }

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_attendance_summary", _get_summary)

    result = await tool_calling_tools.get_attendance_summary(
        caller=EMPLOYEE, token="tok", start_date="2026-01-01", end_date="2026-09-30",
    )

    assert result["status"] == [{"code": "X", "label": None, "days": 2}]


@pytest.mark.asyncio
async def test_get_attendance_summary_error_result_passes_through_unchanged(monkeypatch):
    async def _get_summary(employee_no, start_date, end_date, token=None):
        return {"category": "NOT_FOUND", "error": "no employee found with that employee number"}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_attendance_summary", _get_summary)

    result = await tool_calling_tools.get_attendance_summary(
        caller=EMPLOYEE, token="tok", start_date="2026-01-01", end_date="2026-09-30",
    )

    assert result == {"category": "NOT_FOUND", "error": "no employee found with that employee number"}


@pytest.mark.asyncio
async def test_get_attendance_summary_mcp_failure_is_a_clear_unavailable_message(monkeypatch):
    async def _get_summary(employee_no, start_date, end_date, token=None):
        raise tool_calling_tools.MCPServiceError("boom")

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_attendance_summary", _get_summary)

    result = await tool_calling_tools.get_attendance_summary(
        caller=EMPLOYEE, token="tok", start_date="2026-01-01", end_date="2026-09-30",
    )

    assert result == {"error": "attendance summary is currently unavailable"}


@pytest.mark.asyncio
async def test_error_results_pass_through_projection_unchanged(monkeypatch):
    """Projection only ever applies to a SUCCESS category -- a NOT_FOUND/
    error result must reach the model exactly as-is, never reshaped into a
    misleading "success with empty fields" shape."""
    async def _get_daily(employee_no, date, token=None):
        return {"category": "NOT_FOUND", "record": None, "error": "no attendance record for that date"}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_daily_attendance", _get_daily)

    result = await tool_calling_tools.get_daily_attendance(caller=EMPLOYEE, token="tok", date="2026-08-20")

    assert result == {"category": "NOT_FOUND", "record": None, "error": "no attendance record for that date"}
