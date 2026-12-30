"""Performance regression test for the original expensive workflow this whole resilience-hardening pass traces
back to: "list managers in my department"."""
import asyncio
import json
import time

import pytest

from app.agents.employee import graph as employee_graph
from app.agents.employee import tool_calling_tools
from app.agents.shared import access

CALLER = {"employee_id": "WMI464", "role": "hod", "department": "Project Management"}
_EMPLOYEE_NOS = [f"WMI{i}" for i in range(30)]


@pytest.mark.asyncio
async def test_search_then_management_status_completes_in_bounded_time_under_simulated_latency(monkeypatch):
    """THINK emits two tool_calls in ONE turn (search_employees, get_management_status) over a 30-person
    department."""
    bulk_hierarchy_calls = []
    management_status_calls = []

    async def _search_employees(**kwargs):
        await asyncio.sleep(0.1)  # simulated GreytHR round trip
        return {
            "results": [{"employee_id": no, "name": f"Person {no}"} for no in _EMPLOYEE_NOS],
            "last_synced_at": "unavailable",
        }

    async def _get_bulk_hierarchy_context(employee_nos_arg, token=None):
        bulk_hierarchy_calls.append(list(employee_nos_arg))
        await asyncio.sleep(0.1)  # simulated GreytHR round trip
        return {
            "results": {
                no: {"target_department": "Project Management", "target_cost_centre": None, "manager_chain": []}
                for no in employee_nos_arg
            },
            "last_synced_at": "unavailable",
        }

    async def _authorize(target, hierarchy, token):
        return {"allowed": True, "allowed_fields": None}

    async def _get_management_status(employee_nos_arg, token=None):
        management_status_calls.append(list(employee_nos_arg))
        await asyncio.sleep(0.1)  # simulated GreytHR round trip
        return {
            "results": {
                no: {"is_manager": no == "WMI5", "direct_report_count": 3 if no == "WMI5" else 0}
                for no in employee_nos_arg
            },
            "last_synced_at": "unavailable",
        }

    monkeypatch.setattr(tool_calling_tools.raw_tools, "search_employees", _search_employees)
    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _get_bulk_hierarchy_context)
    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_management_status", _get_management_status)

    state = {
        "messages": [{
            "role": "assistant",
            "tool_calls": [
                {"id": "1", "function": {
                    "name": "search_employees", "arguments": '{"department": "Project Management"}',
                }},
                {"id": "2", "function": {
                    "name": "get_management_status", "arguments": json.dumps({"employee_nos": _EMPLOYEE_NOS}),
                }},
            ],
        }],
        "caller": CALLER, "token": "tok",
    }

    start = time.perf_counter()
    result = await employee_graph.AGENT.action_tool(state)
    elapsed = time.perf_counter() - start

    # Each tool_call's own internal work is search(0.1s)+bulk-auth(0.1s), or bulk-auth(0.1s)+status(0.1s) --
    # ~0.2s per tool_call, but the two tool_calls dispatch CONCURRENTLY, so total must stay near 0.2s, never 30
    # x 0.1s = 3s.
    assert elapsed < 0.35, f"expected ~0.2s bounded by concurrency, took {elapsed:.2f}s"

    # Exactly ONE bulk call PER TOOL (search_employees's own authorization,
    # get_management_status's own authorization) -- never one per employee,
    # regardless of how many employees matched.
    assert len(bulk_hierarchy_calls) == 2
    for call in bulk_hierarchy_calls:
        assert set(call) == set(_EMPLOYEE_NOS)
    assert len(management_status_calls) == 1
    assert set(management_status_calls[0]) == set(_EMPLOYEE_NOS)

    pending = {p["call_id"]: p for p in result["pending_tool_results"]}
    assert len(pending["1"]["result"]["results"]) == 30
    assert pending["2"]["result"]["results"]["WMI5"]["is_manager"] is True


@pytest.mark.asyncio
async def test_scales_with_employee_count_only_through_concurrency_not_call_count(monkeypatch):
    """Doubling the matched-employee count must not double the number of
    bulk-fetch calls, and must not meaningfully change wall-clock time --
    both stay O(1) in employee count, only the PAYLOAD size grows."""
    large_employee_set = [f"WMI{i}" for i in range(200)]
    management_status_calls = []

    async def _get_bulk_hierarchy_context(employee_nos_arg, token=None):
        await asyncio.sleep(0.1)
        return {
            "results": {no: {"target_department": "X", "target_cost_centre": None, "manager_chain": []} for no in employee_nos_arg},
            "last_synced_at": "unavailable",
        }

    async def _authorize(target, hierarchy, token):
        return {"allowed": True, "allowed_fields": None}

    async def _get_management_status(employee_nos_arg, token=None):
        management_status_calls.append(list(employee_nos_arg))
        await asyncio.sleep(0.1)
        return {"results": {no: {"is_manager": False, "direct_report_count": 0} for no in employee_nos_arg}, "last_synced_at": None}

    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _get_bulk_hierarchy_context)
    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_management_status", _get_management_status)

    start = time.perf_counter()
    result = await tool_calling_tools.get_management_status(large_employee_set, caller=CALLER, token="tok")
    elapsed = time.perf_counter() - start

    assert elapsed < 0.3
    assert len(management_status_calls) == 1
    assert len(result["results"]) == 200
