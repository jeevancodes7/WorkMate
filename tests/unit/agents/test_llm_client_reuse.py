"""Coverage for agents/{employee,leave,attendance}/graph.py's LLM httpx connection reuse: previously `_call_llm`
opened a brand-new httpx.AsyncClient."""
import asyncio

import httpx
import pytest

from app.agents.attendance import graph as attendance_graph
from app.agents.employee import graph as employee_graph
from app.agents.leave import graph as leave_graph

_MODULES = [employee_graph.AGENT, leave_graph.AGENT, attendance_graph.AGENT]
_IDS = ["employee", "leave", "attendance"]


@pytest.fixture(autouse=True)
def _reset_http_client_singletons():
    for mod in _MODULES:
        mod._http_client = None
    yield
    for mod in _MODULES:
        mod._http_client = None


def _mock_llm_config(monkeypatch, mod):
    monkeypatch.setattr(
        mod, "get_toolcalling_llm_config",
        lambda: {"base_url": "http://llm.test", "api_key": "test-key", "model": "cerebro-llm"},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("mod", _MODULES, ids=_IDS)
async def test_same_http_client_instance_reused_across_calls(monkeypatch, mod):
    _mock_llm_config(monkeypatch, mod)

    client1 = await mod._get_http_client()
    client2 = await mod._get_http_client()

    assert client1 is client2


@pytest.mark.asyncio
@pytest.mark.parametrize("mod", _MODULES, ids=_IDS)
async def test_http_client_limits_configured(monkeypatch, mod):
    _mock_llm_config(monkeypatch, mod)

    client = await mod._get_http_client()

    limits = client._transport._pool._max_connections  # httpcore internals, but stable enough for a unit assertion
    assert limits == mod._LLM_CLIENT_LIMITS.max_connections


@pytest.mark.asyncio
@pytest.mark.parametrize("mod", _MODULES, ids=_IDS)
async def test_close_http_client_is_idempotent_and_resets_singleton(monkeypatch, mod):
    _mock_llm_config(monkeypatch, mod)

    # No-op before any use.
    await mod.close_http_client()
    assert mod._http_client is None

    client_before = await mod._get_http_client()
    await mod.close_http_client()
    assert mod._http_client is None
    assert client_before.is_closed

    # Idempotent -- calling again after already-closed doesn't raise.
    await mod.close_http_client()

    client_after = await mod._get_http_client()
    assert client_after is not client_before


@pytest.mark.asyncio
@pytest.mark.parametrize("mod", _MODULES, ids=_IDS)
async def test_concurrent_get_http_client_calls_only_construct_one_instance(monkeypatch, mod):
    _mock_llm_config(monkeypatch, mod)
    construction_count = {"n": 0}
    real_async_client = httpx.AsyncClient

    def _counting_async_client(*args, **kwargs):
        construction_count["n"] += 1
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", _counting_async_client)

    clients = await asyncio.gather(*(mod._get_http_client() for _ in range(10)))

    assert construction_count["n"] == 1
    assert all(c is clients[0] for c in clients)


@pytest.mark.asyncio
async def test_main_lifespan_closes_all_mcp_and_http_client_singletons(monkeypatch):
    """main.py's lifespan previously only closed EMPLOYEE's mcp_client -- leave/attendance's own MCP clients
    (and all three domains' new shared LLM httpx clients) were never closed at all."""
    import app.main as main_module

    calls = []

    monkeypatch.setattr(main_module, "get_checkpointer", lambda: _fake_checkpointer())
    monkeypatch.setattr(main_module, "close_checkpointer", _make_tracker(calls, "checkpointer"))
    monkeypatch.setattr(main_module, "build_graph", lambda checkpointer: object())
    monkeypatch.setattr(main_module.mcp_client, "close_client", _make_tracker(calls, "mcp"))
    monkeypatch.setattr(main_module.employee_graph.AGENT, "close_http_client", _make_tracker(calls, "employee_http"))
    monkeypatch.setattr(main_module.leave_graph.AGENT, "close_http_client", _make_tracker(calls, "leave_http"))
    monkeypatch.setattr(main_module.attendance_graph.AGENT, "close_http_client", _make_tracker(calls, "attendance_http"))

    class _FakeApp:
        state = type("S", (), {})()

    async with main_module.lifespan(_FakeApp()):
        pass

    assert set(calls) == {
        "checkpointer", "mcp",
        "employee_http", "leave_http", "attendance_http",
    }


async def _fake_checkpointer():
    return object()


def _make_tracker(calls, name):
    async def _fn(*args, **kwargs):
        calls.append(name)
    return _fn
