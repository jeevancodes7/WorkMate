"""analyze_hr_data's access rules: the LLM picks a scope, never the boundary."""
import pytest

from app.agents.attendance import graph as attendance_graph
from app.agents.employee import graph as employee_graph
from app.agents.employee import tool_calling_tools
from app.agents.leave import graph as leave_graph
from app.agents.shared import analysis


def _caller(role, employee_id="E1"):
    return {"employee_id": employee_id, "role": role, "department": "Sales"}


@pytest.fixture
def sent(monkeypatch):
    calls = []

    async def _call_tool(name, params):
        calls.append(params)
        return type("Result", (), {"data": {"category": "SUCCESS", "people_in_scope": len(calls) and 5}})()

    monkeypatch.setattr(analysis.mcp_client, "call_tool", _call_tool)
    return calls


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["employee", "manager", "hod"])
async def test_only_hr_and_executives_can_analyse_the_company(sent, role):
    for department in (None, "Finance"):
        result = await analysis.analyze_hr_data(
            caller=_caller(role), token="t", dataset="leave", scope="company", department=department)
        assert "not authorized" in result["error"]
    assert sent == []


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["hr", "executive"])
async def test_company_and_department_scope(sent, role):
    await analysis.analyze_hr_data(caller=_caller(role), token="t", dataset="leave", scope="company")
    await analysis.analyze_hr_data(caller=_caller(role), token="t", dataset="leave", scope="company", department="Finance")
    assert [c["scope"] for c in sent] == [{"everyone": True}, {"everyone": True, "department": "Finance"}]


@pytest.mark.asyncio
async def test_team_and_me_always_mean_the_caller(sent):
    for scope in ("me", "team"):
        await analysis.analyze_hr_data(caller=_caller("manager"), token="t", dataset="leave", scope=scope,
                                       employee_no="E999", manager_no="E999", everyone=True)
    assert [c["scope"] for c in sent] == [{"employee_no": "E1"}, {"manager_no": "E1"}]


@pytest.mark.asyncio
@pytest.mark.parametrize("allowed", [True, False])
async def test_another_employee_needs_authorization(sent, monkeypatch, allowed):
    async def _authorize_target(target, caller, token):
        assert target == "E7"
        return {"allowed": allowed}

    monkeypatch.setattr(tool_calling_tools, "_authorize_target", _authorize_target)
    result = await analysis.analyze_hr_data(caller=_caller("manager"), token="t", dataset="leave", scope="employee", employee_no="e7")
    assert ("error" not in result) is allowed
    assert [c["scope"] for c in sent] == ([{"employee_no": "E7"}] if allowed else [])


@pytest.mark.asyncio
async def test_an_unknown_scope_never_reaches_the_data(sent):
    assert "error" in await analysis.analyze_hr_data(caller=_caller("hr"), token="t", dataset="leave", scope="everything")
    assert sent == []


def test_every_agent_can_analyse_and_calculate():
    for dispatch, needs_identity in (
        (employee_graph.AGENT._TOOL_DISPATCH, employee_graph.AGENT._AUTH_REQUIRED),
        (leave_graph.AGENT._TOOL_DISPATCH, leave_graph.AGENT._AUTH_REQUIRED),
        (attendance_graph.AGENT._TOOL_DISPATCH, attendance_graph.AGENT._AUTH_REQUIRED),
    ):
        assert {"analyze_hr_data", "calculate"} <= set(dispatch)
        assert "analyze_hr_data" in needs_identity and "calculate" not in needs_identity


def test_attendance_write_tools_are_still_never_offered():
    offered = {s["function"]["name"] for s in attendance_graph.AGENT._ENABLED_TOOL_SCHEMAS}
    assert not {n for n in offered if n.startswith(("submit", "withdraw", "approve", "reject", "validate"))}


@pytest.mark.asyncio
async def test_nulls_from_the_llm_are_allowed_and_dropped(monkeypatch):
    from app.agents.shared import analysis

    assert "null" in analysis.SCHEMA["function"]["parameters"]["properties"]["department"]["type"]
    assert analysis.SCHEMA["function"]["parameters"]["properties"]["dataset"]["type"] == "string"
    sent = {}

    async def _call_tool(name, params):
        sent.update(params)
        return type("R", (), {"data": {"people_in_scope": 1}})()

    monkeypatch.setattr(analysis.mcp_client, "call_tool", _call_tool)
    await analysis.analyze_hr_data(
        caller={"employee_id": "E1", "role": "employee"}, token="t", dataset="leave", scope="me", department=None,
        having=None, metrics=[{"type": "count", "field": None}])
    assert sent == {"scope": {"employee_no": "E1"}, "dataset": "leave", "metrics": [{"type": "count"}]}


def test_shorthand_the_models_write_is_understood():
    assert analysis._tidy_filters([["days", ">", 3], {"field": "late", "operator": "=", "value": True}]) == [
        {"field": "days", "operator": "gt", "value": 3}, {"field": "late", "operator": "eq", "value": True}]
    assert analysis._tidy_filters(["days", ">", 3]) == [{"field": "days", "operator": "gt", "value": 3}]
    assert analysis._tidy_metric("average(days)") == {"type": "avg", "field": "days"}
    assert analysis._tidy_metric("count") == {"type": "count"}
    assert analysis._tidy_metric({"type": "rate", "filters": [["status", "=", "absent"]]}) == {
        "type": "rate", "filters": [{"field": "status", "operator": "eq", "value": "absent"}]}


def test_average_leave_always_comes_with_the_per_person_figure():
    params = {"metrics": [{"type": "avg", "field": "days", "name": "average_days"}], "sort": {"by": "average_days", "direction": "desc"}}
    assert "per person" in analysis._per_person_too(params)
    assert [(m["type"], m["name"]) for m in params["metrics"]] == [
        ("avg", "days_per_request"), ("sum_per_person", "days_per_person")]
    assert params["sort"] == {"by": "days_per_person", "direction": "desc"}
    params = {"metrics": [{"type": "sum", "field": "days", "name": "total"}], "sort": {"by": "total"}}
    analysis._per_person_too(params)
    assert [m["name"] for m in params["metrics"]] == ["total", "days_per_person"] and params["sort"] == {"by": "total"}
    assert analysis._per_person_too({"metrics": [{"type": "count"}]}) is None
