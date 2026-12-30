"""Coverage for action_tool's concurrent tool_call dispatch (all three of
agents/{employee,leave,attendance}/graph.py) -- fixes a confirmed, real production bug."""
import asyncio
import time

import pytest

from app.agents.attendance import graph as attendance_graph
from app.agents.employee import graph as employee_graph
from app.agents.leave import graph as leave_graph

CALLER = {"employee_id": "WMI901", "role": "employee", "department": "Software Development"}

# (module, AgentState-shaped dict builder helper is unnecessary -- action_tool
# only reads state["messages"][-1], state["caller"], state["token"])
_MODULES = [employee_graph.AGENT, leave_graph.AGENT, attendance_graph.AGENT]


def _tool_call(call_id: str, name: str, args: dict) -> dict:
    return {"id": call_id, "function": {"name": name, "arguments": "{}" if not args else str(args).replace("'", '"')}}


def _state_with_calls(calls: list[dict]) -> dict:
    return {
        "messages": [{"role": "assistant", "tool_calls": calls}],
        "caller": CALLER,
        "token": "tok",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("mod", _MODULES, ids=["employee", "leave", "attendance"])
async def test_independent_tool_calls_run_concurrently(monkeypatch, mod):
    """Two tool_calls that each take 0.2s must complete in ~0.2s total
    (concurrent), not ~0.4s (serial) -- the exact defect being fixed."""
    async def _slow_a(**kwargs):
        await asyncio.sleep(0.2)
        return {"ok": "a"}

    async def _slow_b(**kwargs):
        await asyncio.sleep(0.2)
        return {"ok": "b"}

    monkeypatch.setattr(mod, "_TOOL_DISPATCH", {"tool_a": _slow_a, "tool_b": _slow_b})
    monkeypatch.setattr(mod, "_AUTH_REQUIRED", set())

    calls = [_tool_call("1", "tool_a", {}), _tool_call("2", "tool_b", {})]
    state = _state_with_calls(calls)

    start = time.perf_counter()
    result = await mod.action_tool(state)
    elapsed = time.perf_counter() - start

    assert elapsed < 0.35, f"expected concurrent dispatch (~0.2s), took {elapsed:.2f}s -- looks serialized"
    assert len(result["pending_tool_results"]) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("mod", _MODULES, ids=["employee", "leave", "attendance"])
async def test_pending_results_preserve_tool_call_order(monkeypatch, mod):
    """Even when the SLOWER call is listed first, pending_tool_results
    must come back in THINK's original tool_calls order (asyncio.gather
    preserves input order in its results, unlike as-completed patterns)."""
    async def _slow_first(**kwargs):
        await asyncio.sleep(0.1)
        return {"who": "first"}

    async def _fast_second(**kwargs):
        return {"who": "second"}

    monkeypatch.setattr(mod, "_TOOL_DISPATCH", {"slow": _slow_first, "fast": _fast_second})
    monkeypatch.setattr(mod, "_AUTH_REQUIRED", set())

    calls = [_tool_call("call-slow", "slow", {}), _tool_call("call-fast", "fast", {})]
    state = _state_with_calls(calls)

    result = await mod.action_tool(state)
    pending = result["pending_tool_results"]

    assert [p["call_id"] for p in pending] == ["call-slow", "call-fast"]
    assert pending[0]["result"] == {"who": "first"}
    assert pending[1]["result"] == {"who": "second"}


@pytest.mark.asyncio
@pytest.mark.parametrize("mod", _MODULES, ids=["employee", "leave", "attendance"])
async def test_one_failing_tool_call_does_not_block_the_others(monkeypatch, mod):
    """A raising tool_call must still let every other concurrently- dispatched tool_call in the same batch
    complete normally, with the failing one's own result carrying {"error": ...}."""
    async def _boom(**kwargs):
        raise RuntimeError("downstream unavailable")

    async def _fine(**kwargs):
        return {"ok": True}

    monkeypatch.setattr(mod, "_TOOL_DISPATCH", {"boom": _boom, "fine": _fine})
    monkeypatch.setattr(mod, "_AUTH_REQUIRED", set())

    calls = [_tool_call("1", "boom", {}), _tool_call("2", "fine", {})]
    state = _state_with_calls(calls)

    result = await mod.action_tool(state)
    pending = {p["call_id"]: p for p in result["pending_tool_results"]}

    assert "error" in pending["1"]["result"]
    assert pending["2"]["result"] == {"ok": True}


@pytest.mark.asyncio
@pytest.mark.parametrize("mod", _MODULES, ids=["employee", "leave", "attendance"])
async def test_auth_required_tools_receive_caller_and_token(monkeypatch, mod):
    """Tools marked as requiring auth must still get caller/token injected
    -- concurrency must not change dispatch semantics, only timing."""
    received = {}

    async def _needs_auth(**kwargs):
        received.update(kwargs)
        return {"ok": True}

    monkeypatch.setattr(mod, "_TOOL_DISPATCH", {"needs_auth": _needs_auth})
    monkeypatch.setattr(mod, "_AUTH_REQUIRED", {"needs_auth"})

    calls = [_tool_call("1", "needs_auth", {})]
    state = _state_with_calls(calls)

    await mod.action_tool(state)

    assert received["caller"] == CALLER
    assert received["token"] == "tok"


@pytest.mark.asyncio
@pytest.mark.parametrize("mod", _MODULES, ids=["employee", "leave", "attendance"])
async def test_no_tool_calls_returns_empty_pending_results(mod):
    state = _state_with_calls([])
    result = await mod.action_tool(state)
    assert result == {"pending_tool_results": []}
