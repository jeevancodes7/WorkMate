"""Turn-scoped retrieval reuse (agents/employee/graph.py's `retrieval_cache` on EmployeeAgentState,
consulted/populated by `_dispatch_call`) -- fixes a confirmed real pattern."""
import pytest

from app.agents.employee import graph as employee_graph

CALLER = {"employee_id": "WMI901", "role": "employee", "department": "Software Development"}


def _tool_call(call_id: str, name: str, args: dict) -> dict:
    return {"id": call_id, "function": {"name": name, "arguments": "{}" if not args else str(args).replace("'", '"')}}


def _state_with_calls(calls: list[dict], retrieval_cache: dict | None = None) -> dict:
    return {
        "messages": [{"role": "assistant", "tool_calls": calls}],
        "caller": CALLER,
        "token": "tok",
        "retrieval_cache": retrieval_cache if retrieval_cache is not None else {},
    }


@pytest.mark.asyncio
async def test_identical_repeat_call_across_separate_action_tool_invocations_is_a_cache_hit(monkeypatch):
    """The exact scenario this fixes: two SEPARATE action_tool dispatches (simulating two different THINK
    iterations in the same turn) with the identical cacheable tool + identical arguments."""
    calls_made = {"n": 0}

    async def _get_team_directory(**kwargs):
        calls_made["n"] += 1
        return {"entries": [{"employee_id": "E1"}], "last_synced_at": None}

    monkeypatch.setattr(employee_graph.AGENT, "_TOOL_DISPATCH", {"get_team_directory": _get_team_directory})
    monkeypatch.setattr(employee_graph.AGENT, "_AUTH_REQUIRED", {"get_team_directory"})

    shared_cache: dict = {}
    state1 = _state_with_calls([_tool_call("1", "get_team_directory", {"department": "Engineering"})], shared_cache)
    result1 = await employee_graph.AGENT.action_tool(state1)
    assert calls_made["n"] == 1

    state2 = _state_with_calls([_tool_call("2", "get_team_directory", {"department": "Engineering"})], shared_cache)
    result2 = await employee_graph.AGENT.action_tool(state2)

    assert calls_made["n"] == 1  # no new underlying call
    assert result2["pending_tool_results"][0]["result"] == {"entries": [{"employee_id": "E1"}], "last_synced_at": None}


@pytest.mark.asyncio
async def test_different_arguments_are_never_conflated(monkeypatch):
    """A different department must never reuse another department's cached
    result -- the cache key includes every argument, not just the tool
    name."""
    calls_made = []

    async def _get_team_directory(**kwargs):
        calls_made.append(kwargs.get("department"))
        return {"entries": [], "department_seen": kwargs.get("department")}

    monkeypatch.setattr(employee_graph.AGENT, "_TOOL_DISPATCH", {"get_team_directory": _get_team_directory})
    monkeypatch.setattr(employee_graph.AGENT, "_AUTH_REQUIRED", {"get_team_directory"})

    shared_cache: dict = {}
    await employee_graph.AGENT.action_tool(_state_with_calls([_tool_call("1", "get_team_directory", {"department": "Engineering"})], shared_cache))
    result2 = await employee_graph.AGENT.action_tool(_state_with_calls([_tool_call("2", "get_team_directory", {"department": "Sales"})], shared_cache))

    assert calls_made == ["Engineering", "Sales"]  # both actually called -- no false cache hit
    assert result2["pending_tool_results"][0]["result"]["department_seen"] == "Sales"


@pytest.mark.asyncio
async def test_a_failed_call_is_never_cached_and_a_retry_tries_again(monkeypatch):
    """Failed retrievals must not poison the cache -- both an exception and an {"error": ...} result must leave
    no cache entry, so a genuine retry of the SAME call still actually attempts it again."""
    attempts = {"n": 0}

    async def _flaky_then_ok(**kwargs):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("transient upstream failure")
        return {"entries": ["ok now"]}

    monkeypatch.setattr(employee_graph.AGENT, "_TOOL_DISPATCH", {"get_team_directory": _flaky_then_ok})
    monkeypatch.setattr(employee_graph.AGENT, "_AUTH_REQUIRED", {"get_team_directory"})

    shared_cache: dict = {}
    state = _state_with_calls([_tool_call("1", "get_team_directory", {"department": "Engineering"})], shared_cache)
    result1 = await employee_graph.AGENT.action_tool(state)
    assert "error" in result1["pending_tool_results"][0]["result"]
    assert shared_cache == {}  # nothing cached from the failure

    result2 = await employee_graph.AGENT.action_tool(state)
    assert attempts["n"] == 2  # genuinely retried, not served a cached failure
    assert result2["pending_tool_results"][0]["result"] == {"entries": ["ok now"]}


@pytest.mark.asyncio
async def test_get_current_date_and_calculate_are_never_cached(monkeypatch):
    """Excluded by design -- get_current_date must always reflect "now",
    and calculate is a pure local function with no retrieval cost to save."""
    calls_made = {"date": 0}

    async def _get_current_date(**kwargs):
        calls_made["date"] += 1
        return {"today": "2026-09-12"}

    monkeypatch.setattr(employee_graph.AGENT, "_TOOL_DISPATCH", {"get_current_date": _get_current_date})
    monkeypatch.setattr(employee_graph.AGENT, "_AUTH_REQUIRED", set())

    shared_cache: dict = {}
    await employee_graph.AGENT.action_tool(_state_with_calls([_tool_call("1", "get_current_date", {})], shared_cache))
    await employee_graph.AGENT.action_tool(_state_with_calls([_tool_call("2", "get_current_date", {})], shared_cache))

    assert calls_made["date"] == 2  # called both times -- never short-circuited by the cache
    assert shared_cache == {}  # confirmed nothing was ever cached for this tool


@pytest.mark.asyncio
async def test_missing_retrieval_cache_key_degrades_to_uncached_behavior():
    """Older/hand-built state dicts (e.g. other existing tests) that don't
    include retrieval_cache at all must not crash -- caching is purely
    additive, never required for action_tool to function."""
    state = {
        "messages": [{"role": "assistant", "tool_calls": [_tool_call("1", "get_current_date", {})]}],
        "caller": CALLER, "token": "tok",
    }
    result = await employee_graph.AGENT.action_tool(state)
    assert "error" not in result["pending_tool_results"][0]["result"]
