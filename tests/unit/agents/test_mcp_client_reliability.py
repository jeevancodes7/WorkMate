"""Coverage for agents/{employee,leave,attendance}/mcp_client.py's resilience hardening:"""
import asyncio

import pytest

from app.agents.shared import mcp_client as shared_mcp_client
from app.config import MCP_CALL_CONCURRENCY_LIMIT, MCP_INIT_TIMEOUT_SECONDS, MCP_TOOL_CALL_TIMEOUT_SECONDS

_MODULES = [shared_mcp_client]
_IDS = ["shared"]


@pytest.fixture(autouse=True)
def _reset_client_singletons():
    """Each module's lazy Client singleton must not leak across tests --
    reset before and after every test."""
    for mod in _MODULES:
        mod._client = None
        mod._client_cm = None
    yield
    for mod in _MODULES:
        mod._client = None
        mod._client_cm = None


class _FakeClientCM:
    """Duck-typed stand-in for the async context manager fastmcp.Client()
    normally returns -- records constructor kwargs without touching any
    real network/session handshake."""

    def __init__(self, url, **kwargs):
        self.url = url
        self.kwargs = kwargs

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def call_tool(self, name, params):
        return {"tool": name, "params": params}


@pytest.mark.asyncio
@pytest.mark.parametrize("mod", _MODULES, ids=_IDS)
async def test_client_constructed_with_tool_call_timeout_and_init_timeout(monkeypatch, mod):
    captured = {}

    def _fake_client(url, **kwargs):
        captured["url"] = url
        captured["kwargs"] = kwargs
        return _FakeClientCM(url, **kwargs)

    monkeypatch.setattr(mod, "Client", _fake_client)

    await mod.get_client()

    assert captured["kwargs"]["timeout"] == MCP_TOOL_CALL_TIMEOUT_SECONDS
    assert captured["kwargs"]["init_timeout"] == MCP_INIT_TIMEOUT_SECONDS


@pytest.mark.asyncio
@pytest.mark.parametrize("mod", _MODULES, ids=_IDS)
async def test_concurrency_semaphore_bounds_in_flight_calls(monkeypatch, mod):
    """No more than MCP_CALL_CONCURRENCY_LIMIT calls may be truly
    in-flight (past the semaphore, inside the actual call) at once."""
    monkeypatch.setattr(mod, "_call_semaphore", asyncio.Semaphore(3))
    in_flight = {"current": 0, "peak": 0}

    class _SlowFakeClientCM(_FakeClientCM):
        async def call_tool(self, name, params):
            in_flight["current"] += 1
            in_flight["peak"] = max(in_flight["peak"], in_flight["current"])
            await asyncio.sleep(0.02)
            in_flight["current"] -= 1
            return {"tool": name}

    monkeypatch.setattr(mod, "Client", lambda url, **kw: _SlowFakeClientCM(url, **kw))

    await asyncio.gather(*(mod.call_tool("some_tool", {}) for _ in range(10)))

    assert in_flight["peak"] <= 3


@pytest.mark.asyncio
@pytest.mark.parametrize("mod", _MODULES, ids=_IDS)
async def test_concurrency_semaphore_releases_on_exception(monkeypatch, mod):
    """A raising call must not leave the semaphore permanently held --
    subsequent calls must still be able to acquire it."""
    monkeypatch.setattr(mod, "_call_semaphore", asyncio.Semaphore(2))

    class _BoomClientCM(_FakeClientCM):
        async def call_tool(self, name, params):
            raise RuntimeError("downstream unavailable")

    monkeypatch.setattr(mod, "Client", lambda url, **kw: _BoomClientCM(url, **kw))

    for _ in range(5):
        with pytest.raises(RuntimeError):
            await mod.call_tool("some_tool", {})

    # If any permit were left held, this would hang instead of raising -- bounded by a generous-but-finite wait
    # so a real deadlock fails the test instead of hanging the whole suite.
    async def _gather_two():
        return await asyncio.gather(
            *(mod.call_tool("some_tool", {}) for _ in range(2)), return_exceptions=True,
        )

    results = await asyncio.wait_for(_gather_two(), timeout=2.0)
    assert all(isinstance(r, RuntimeError) for r in results)


@pytest.mark.asyncio
@pytest.mark.parametrize("mod", _MODULES, ids=_IDS)
async def test_semaphore_wait_is_measurable(monkeypatch, mod):
    """An uncontended call's semaphore wait is ~0; a call forced to queue
    behind a full semaphore measurably waits -- both must be observable
    (logged), not just silently absorbed."""
    monkeypatch.setattr(mod, "_call_semaphore", asyncio.Semaphore(1))
    logged_waits = []

    orig_info = mod.logger.info

    def _capture_info(msg, *args, **kwargs):
        extra = kwargs.get("extra") or {}
        if "semaphore_wait_ms" in extra:
            logged_waits.append(extra["semaphore_wait_ms"])
        return orig_info(msg, *args, **kwargs)

    monkeypatch.setattr(mod.logger, "info", _capture_info)

    class _SlowFakeClientCM(_FakeClientCM):
        async def call_tool(self, name, params):
            await asyncio.sleep(0.05)
            return {"tool": name}

    monkeypatch.setattr(mod, "Client", lambda url, **kw: _SlowFakeClientCM(url, **kw))

    await asyncio.gather(mod.call_tool("a", {}), mod.call_tool("b", {}))

    assert len(logged_waits) == 2
    # One of the two calls had to queue behind the semaphore=1 slot.
    assert max(logged_waits) > 0


@pytest.mark.asyncio
@pytest.mark.parametrize("mod", _MODULES, ids=_IDS)
async def test_stale_connection_retry_still_works_under_semaphore(monkeypatch, mod):
    """The existing "not connected" reconnect-once behavior must keep
    working with the concurrency semaphore wrapping it -- no interaction/
    deadlock between the two mechanisms."""
    attempts = {"n": 0}

    class _FlakyThenFineClientCM(_FakeClientCM):
        async def call_tool(self, name, params):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise RuntimeError("Client is not connected. Use the 'async with client:' context manager first.")
            return {"tool": name, "recovered": True}

    monkeypatch.setattr(mod, "Client", lambda url, **kw: _FlakyThenFineClientCM(url, **kw))

    result = await mod.call_tool("some_tool", {})

    assert result == {"tool": "some_tool", "recovered": True}
    assert attempts["n"] == 2
