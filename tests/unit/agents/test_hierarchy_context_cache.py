"""Retrieval-duplication fix -- attendance/leave's turn-scoped hierarchy-context cache."""
import asyncio

import pytest

from app.agents.attendance import graph as attendance_graph
from app.agents.attendance import tool_calling_tools as attendance_tct
from app.agents.leave import graph as leave_graph
from app.agents.leave import tool_calling_tools as leave_tct
from app.agents.shared import access

MANAGER = {"employee_id": "WMI839", "role": "manager", "department": "Software Development"}


def _tool_call(call_id: str, name: str, args: dict) -> dict:
    return {"id": call_id, "function": {"name": name, "arguments": "{}" if not args else str(args).replace("'", '"')}}


def _state_with_calls(calls: list[dict], caller: dict = MANAGER, token: str = "tok") -> dict:
    return {"messages": [{"role": "assistant", "tool_calls": calls}], "caller": caller, "token": token}


async def _authorize_manager_chain(target, hierarchy, token):
    return {"allowed": "WMI839" in (hierarchy or {}).get("manager_chain", [])}


# A + B (attendance): multiple named employees -> hierarchy resolved ONCE, correct data returned for each.

@pytest.mark.asyncio
async def test_attendance_manager_multi_employee_resolves_hierarchy_once(monkeypatch):
    bulk_calls = []

    async def _bulk(employee_nos, token=None):
        bulk_calls.append(sorted(employee_nos))
        return {"results": {
            "EMP1": {"target_department": "Software Development", "target_cost_centre": None, "manager_chain": ["WMI839"]},
            "EMP2": {"target_department": "Software Development", "target_cost_centre": None, "manager_chain": ["WMI839"]},
        }}

    # Real mcpservice response shape ({"category","record":{...}}) -- tool_calling_tools.py now explicitly
    # projects this, so the mock must return a realistic shape too.
    async def _get_daily(employee_no, date, token=None):
        # check_in carries employee_no here purely so this test can still
        # verify call_id "1"/"2" each got back THEIR OWN employee's result
        # (not swapped) -- a real response never puts an employee_no here.
        return {"category": "SUCCESS", "record": {
            "date": date, "status": "present", "check_in": employee_no, "check_out": "18:00", "work_hours": 9.0,
        }}

    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _bulk)
    monkeypatch.setattr(access, "authorize", _authorize_manager_chain)
    monkeypatch.setattr(attendance_tct.raw_tools, "get_daily_attendance", _get_daily)
    monkeypatch.setattr(attendance_graph.AGENT, "_TOOL_DISPATCH", {"get_daily_attendance": attendance_tct.get_daily_attendance})
    monkeypatch.setattr(attendance_graph.AGENT, "_AUTH_REQUIRED", {"get_daily_attendance"})

    access.reset_hierarchy_cache()
    calls = [
        _tool_call("1", "get_daily_attendance", {"employee_no": "EMP1", "date": "2026-09-14"}),
        _tool_call("2", "get_daily_attendance", {"employee_no": "EMP2", "date": "2026-09-14"}),
    ]
    result = await attendance_graph.AGENT.action_tool(_state_with_calls(calls))

    assert bulk_calls == [["EMP1", "EMP2"]]  # ONE bulk call covering both targets, not two/seven
    pending = {p["call_id"]: p["result"] for p in result["pending_tool_results"]}
    assert pending["1"]["record"]["check_in"] == "EMP1"
    assert pending["2"]["record"]["check_in"] == "EMP2"


# ---------------------------------------------------------------------------
# C (attendance): an out-of-team employee is still denied.
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_attendance_out_of_team_employee_still_denied(monkeypatch):
    async def _bulk(employee_nos, token=None):
        return {"results": {"OUTSIDER": {"target_department": "Finance", "target_cost_centre": None, "manager_chain": ["SOMEONE_ELSE"]}}}

    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _bulk)
    monkeypatch.setattr(access, "authorize", _authorize_manager_chain)
    monkeypatch.setattr(attendance_graph.AGENT, "_TOOL_DISPATCH", {"get_daily_attendance": attendance_tct.get_daily_attendance})
    monkeypatch.setattr(attendance_graph.AGENT, "_AUTH_REQUIRED", {"get_daily_attendance"})

    access.reset_hierarchy_cache()
    calls = [_tool_call("1", "get_daily_attendance", {"employee_no": "OUTSIDER", "date": "2026-09-14"})]
    result = await attendance_graph.AGENT.action_tool(_state_with_calls(calls))

    assert "error" in result["pending_tool_results"][0]["result"]


# D (attendance): mixed authorized + unauthorized targets in ONE batch -- still resolved via a single bulk call,
# and each authorized correctly.

@pytest.mark.asyncio
async def test_attendance_mixed_authorized_and_unauthorized_targets_in_one_batch(monkeypatch):
    bulk_calls = []

    async def _bulk(employee_nos, token=None):
        bulk_calls.append(sorted(employee_nos))
        return {"results": {
            "INSIDER": {"target_department": "Software Development", "target_cost_centre": None, "manager_chain": ["WMI839"]},
            "OUTSIDER": {"target_department": "Finance", "target_cost_centre": None, "manager_chain": ["SOMEONE_ELSE"]},
        }}

    async def _get_daily(employee_no, date, token=None):
        # check_in carries employee_no here purely so this test can still
        # verify which call got the real (authorized) result.
        return {"category": "SUCCESS", "record": {
            "date": date, "status": "present", "check_in": employee_no, "check_out": "18:00", "work_hours": 9.0,
        }}

    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _bulk)
    monkeypatch.setattr(access, "authorize", _authorize_manager_chain)
    monkeypatch.setattr(attendance_tct.raw_tools, "get_daily_attendance", _get_daily)
    monkeypatch.setattr(attendance_graph.AGENT, "_TOOL_DISPATCH", {"get_daily_attendance": attendance_tct.get_daily_attendance})
    monkeypatch.setattr(attendance_graph.AGENT, "_AUTH_REQUIRED", {"get_daily_attendance"})

    access.reset_hierarchy_cache()
    calls = [
        _tool_call("1", "get_daily_attendance", {"employee_no": "INSIDER", "date": "2026-09-14"}),
        _tool_call("2", "get_daily_attendance", {"employee_no": "OUTSIDER", "date": "2026-09-14"}),
    ]
    result = await attendance_graph.AGENT.action_tool(_state_with_calls(calls))
    pending = {p["call_id"]: p["result"] for p in result["pending_tool_results"]}

    assert bulk_calls == [["INSIDER", "OUTSIDER"]]  # single bulk call for the whole mixed batch
    assert pending["1"]["record"]["check_in"] == "INSIDER"
    assert "error" in pending["2"]


# ---------------------------------------------------------------------------
# E (attendance): a single-employee request still works, unregressed.
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_attendance_single_employee_request_still_works(monkeypatch):
    bulk_calls = []

    async def _bulk(employee_nos, token=None):
        bulk_calls.append(list(employee_nos))
        return {"results": {"EMP1": {"target_department": "Software Development", "target_cost_centre": None, "manager_chain": ["WMI839"]}}}

    async def _get_daily(employee_no, date, token=None):
        return {"category": "SUCCESS", "employee_no": employee_no}

    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _bulk)
    monkeypatch.setattr(access, "authorize", _authorize_manager_chain)
    monkeypatch.setattr(attendance_tct.raw_tools, "get_daily_attendance", _get_daily)
    monkeypatch.setattr(attendance_graph.AGENT, "_TOOL_DISPATCH", {"get_daily_attendance": attendance_tct.get_daily_attendance})
    monkeypatch.setattr(attendance_graph.AGENT, "_AUTH_REQUIRED", {"get_daily_attendance"})

    access.reset_hierarchy_cache()
    calls = [_tool_call("1", "get_daily_attendance", {"employee_no": "EMP1", "date": "2026-09-14"})]
    result = await attendance_graph.AGENT.action_tool(_state_with_calls(calls))

    assert bulk_calls == [["EMP1"]]
    assert result["pending_tool_results"][0]["result"]["category"] == "SUCCESS"


# F (attendance): existing team-attendance bulk flow (get_team_directory via mcp_client + bulk
# get_team_attendance) is unaffected by this cache.

@pytest.mark.asyncio
async def test_attendance_existing_team_attendance_bulk_flow_unregressed(monkeypatch):
    async def _call_tool(name, params):
        assert name == "get_team_directory"
        assert params == {"manager_no": MANAGER["employee_id"]}

        class _Result:
            data = {"entries": [{"employee_id": "EMP1", "name": "Alice"}, {"employee_id": "EMP2", "name": "Bob"}]}
        return _Result()

    async def _get_team(employee_nos, date, token=None):
        return {"category": "SUCCESS", "date": date, "entries": [{"employee_no": en} for en in employee_nos]}

    monkeypatch.setattr("app.agents.shared.mcp_client.call_tool", _call_tool)
    monkeypatch.setattr(attendance_tct.raw_tools, "get_team_attendance", _get_team)

    result = await attendance_tct.get_team_attendance(caller=MANAGER, token="tok", date="2026-09-14")

    assert [e["employee_no"] for e in result["entries"]] == ["EMP1", "EMP2"]
    assert result["entries"][0]["name"] == "Alice"


# A + G (leave): the identical multi-employee dedup, and leave flows in general are not regressed.

@pytest.mark.asyncio
async def test_leave_manager_multi_employee_resolves_hierarchy_once(monkeypatch):
    bulk_calls = []

    async def _bulk(employee_nos, token=None):
        bulk_calls.append(sorted(employee_nos))
        return {"results": {
            "EMP1": {"target_department": "Software Development", "target_cost_centre": None, "manager_chain": ["WMI839"]},
            "EMP2": {"target_department": "Software Development", "target_cost_centre": None, "manager_chain": ["WMI839"]},
        }}

    async def _get_balance(employee_no, year, token=None):
        return {"category": "SUCCESS", "employee_no": employee_no}

    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _bulk)
    monkeypatch.setattr(access, "authorize", _authorize_manager_chain)
    monkeypatch.setattr(leave_tct.raw_tools, "get_leave_balance", _get_balance)
    monkeypatch.setattr(leave_graph.AGENT, "_TOOL_DISPATCH", {"get_leave_balance": leave_tct.get_leave_balance})
    monkeypatch.setattr(leave_graph.AGENT, "_AUTH_REQUIRED", {"get_leave_balance"})

    access.reset_hierarchy_cache()
    calls = [
        _tool_call("1", "get_leave_balance", {"employee_no": "EMP1", "year": 2026}),
        _tool_call("2", "get_leave_balance", {"employee_no": "EMP2", "year": 2026}),
    ]
    result = await leave_graph.AGENT.action_tool(_state_with_calls(calls))

    assert bulk_calls == [["EMP1", "EMP2"]]  # ONE bulk call, not one per named employee
    pending = {p["call_id"]: p["result"] for p in result["pending_tool_results"]}
    assert pending["1"]["employee_no"] == "EMP1"
    assert pending["2"]["employee_no"] == "EMP2"


@pytest.mark.asyncio
async def test_leave_out_of_team_employee_still_denied(monkeypatch):
    async def _bulk(employee_nos, token=None):
        return {"results": {"OUTSIDER": {"target_department": "Finance", "target_cost_centre": None, "manager_chain": ["SOMEONE_ELSE"]}}}

    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _bulk)
    monkeypatch.setattr(access, "authorize", _authorize_manager_chain)
    monkeypatch.setattr(leave_graph.AGENT, "_TOOL_DISPATCH", {"get_leave_balance": leave_tct.get_leave_balance})
    monkeypatch.setattr(leave_graph.AGENT, "_AUTH_REQUIRED", {"get_leave_balance"})

    access.reset_hierarchy_cache()
    calls = [_tool_call("1", "get_leave_balance", {"employee_no": "OUTSIDER", "year": 2026})]
    result = await leave_graph.AGENT.action_tool(_state_with_calls(calls))

    assert "error" in result["pending_tool_results"][0]["result"]


@pytest.mark.asyncio
async def test_leave_existing_team_leave_calendar_bulk_flow_unregressed(monkeypatch):
    """get_team_leave_calendar's own team-resolution path (get_team_directory via mcp_client) is untouched by
    this cache, same as attendance's get_team_attendance."""
    async def _call_tool(name, params):
        assert name == "get_team_directory"
        assert params == {"manager_no": MANAGER["employee_id"]}

        class _Result:
            data = {"entries": [{"employee_id": "EMP1", "name": "Alice"}]}
        return _Result()

    async def _get_calendar(employee_nos, start_date, end_date, token=None):
        return {"category": "SUCCESS", "entries": [{"employee_no": en} for en in employee_nos]}

    monkeypatch.setattr("app.agents.shared.mcp_client.call_tool", _call_tool)
    monkeypatch.setattr(leave_tct.raw_tools, "get_team_leave_calendar", _get_calendar)

    result = await leave_tct.get_team_leave_calendar(caller=MANAGER, token="tok")

    assert result["entries"][0]["employee_no"] == "EMP1"
    assert result["entries"][0]["name"] == "Alice"


# H: different users cannot reuse another user's cached authorization/team context -- a fresh Task (simulating a
# new, unrelated turn) must never see a prior turn's populated cache, proving this is NOT a global/shared cache.

@pytest.mark.asyncio
async def test_different_users_cannot_reuse_another_users_cached_context(monkeypatch):
    async def _bulk(employee_nos, token=None):
        return {"results": {"TEAM_A_MEMBER": {
            "target_department": "Sales", "target_cost_centre": None, "manager_chain": ["MANAGER_A"],
        }}}

    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _bulk)

    async def _user_a_turn():
        access.reset_hierarchy_cache()
        return await access.resolve_hierarchy("TEAM_A_MEMBER", token="tok-a")

    resolved_for_a = await asyncio.create_task(_user_a_turn())
    assert resolved_for_a["manager_chain"] == ["MANAGER_A"]

    async def _user_b_turn():
        # A brand-new turn/task, never having called reset_hierarchy_context_
        # cache() itself -- must NOT inherit user A's already-populated cache.
        return access._hierarchy_cache.get()

    cache_seen_by_b = await asyncio.create_task(_user_b_turn())
    assert cache_seen_by_b is None


# I: concurrent requests from different users/turns remain isolated -- two turns running AT THE SAME TIME, each
# resolving a DIFFERENT target, must never see or be affected by each other's cache contents.

@pytest.mark.asyncio
async def test_concurrent_turns_from_different_users_remain_isolated(monkeypatch):
    bulk_calls = []

    async def _bulk(employee_nos, token=None):
        bulk_calls.append((token, tuple(employee_nos)))
        await asyncio.sleep(0.05)  # force interleaving between the two concurrent turns
        if token == "tok-a":
            return {"results": {"TEAM_A_MEMBER": {"target_department": "Sales", "target_cost_centre": None, "manager_chain": ["MANAGER_A"]}}}
        return {"results": {"TEAM_B_MEMBER": {"target_department": "Marketing", "target_cost_centre": None, "manager_chain": ["MANAGER_B"]}}}

    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _bulk)

    async def _turn(target: str, token: str):
        access.reset_hierarchy_cache()
        resolved = await access.resolve_hierarchy(target, token=token)
        # The turn's OWN cache must contain only its OWN target -- never the
        # concurrently-running other turn's target, even mid-flight.
        cache = access._hierarchy_cache.get()
        return resolved, set(cache.keys())

    (result_a, keys_a), (result_b, keys_b) = await asyncio.gather(
        asyncio.create_task(_turn("TEAM_A_MEMBER", "tok-a")),
        asyncio.create_task(_turn("TEAM_B_MEMBER", "tok-b")),
    )

    assert result_a["manager_chain"] == ["MANAGER_A"]
    assert result_b["manager_chain"] == ["MANAGER_B"]
    assert keys_a == {"TEAM_A_MEMBER"}
    assert keys_b == {"TEAM_B_MEMBER"}
    # Each turn resolved its own target via its own bulk call -- never merged
    # into a single cross-user call, and never reused the other's result.
    assert sorted(bulk_calls) == [("tok-a", ("TEAM_A_MEMBER",)), ("tok-b", ("TEAM_B_MEMBER",))]
