"""mcpservice's FastMCP server -- service-to-service authentication."""
import asyncio
import time
from contextlib import asynccontextmanager

import httpx
import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from jose import jwt

from app.mcp_server import mcp
from libs.service_auth import ServiceTokenAuth, mint_service_token

_BASE_URL = "http://mcpservice.test"


@asynccontextmanager
async def _lifespan_started(app):
    """httpx.ASGITransport doesn't run ASGI lifespan events on its own -- FastMCP's StreamableHTTPSessionManager
    needs its startup event to have run first."""
    startup_complete = asyncio.Event()
    shutdown_complete = asyncio.Event()

    async def _receive():
        if not startup_complete.is_set():
            return {"type": "lifespan.startup"}
        await shutdown_complete.wait()
        return {"type": "lifespan.shutdown"}

    messages: list[dict] = []

    async def _send(message):
        messages.append(message)
        if message["type"] == "lifespan.startup.complete":
            startup_complete.set()

    task = asyncio.create_task(app({"type": "lifespan"}, _receive, _send))
    await startup_complete.wait()
    try:
        yield
    finally:
        shutdown_complete.set()
        try:
            await asyncio.wait_for(task, timeout=5)
        except asyncio.TimeoutError:
            task.cancel()


def _asgi_client_factory(app):
    def _factory(headers=None, timeout=None, auth=None, **kwargs):
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=_BASE_URL, headers=headers, timeout=timeout, auth=auth, **kwargs,
        )
    return _factory


def _transport(app, auth=None) -> StreamableHttpTransport:
    return StreamableHttpTransport(f"{_BASE_URL}/mcp", auth=auth, httpx_client_factory=_asgi_client_factory(app))


@pytest.mark.asyncio
async def test_authenticated_agentservice_call_succeeds(monkeypatch):
    """The exact mechanism each of the three agentservice mcp_client.py
    files now uses: Client(transport, auth=ServiceTokenAuth()) -- a fresh
    per-request token, verified by the real server-side middleware."""
    import app.leave_mcp.tools as leave_tools

    async def _fake_get_balance(client, employee_no, year):
        return {"category": "SUCCESS", "balances": []}

    monkeypatch.setattr(leave_tools.leave_query, "get_balance", _fake_get_balance)

    app = mcp.http_app()
    async with _lifespan_started(app):
        async with Client(_transport(app, auth=ServiceTokenAuth())) as client:
            result = await client.call_tool("get_leave_balance", {"employee_no": "E1", "year": 2026})

    assert result.data["category"] == "SUCCESS"


@pytest.mark.asyncio
async def test_unauthenticated_request_is_rejected():
    """No Authorization header at all -- the exact shape of the confirmed
    live gap: a direct, unauthenticated MCP client pointed at this server."""
    app = mcp.http_app()
    async with _lifespan_started(app):
        with pytest.raises(Exception):
            async with Client(_transport(app, auth=None)) as client:
                await client.call_tool("get_leave_balance", {"employee_no": "E1", "year": 2026})


@pytest.mark.asyncio
async def test_invalid_service_credential_is_rejected():
    """A token signed with the WRONG secret -- simulates a caller that
    isn't genuinely agentservice, not just "no token at all"."""
    now = int(time.time())
    forged_token = jwt.encode(
        {"iss": "agentservice", "aud": "mcpservice", "iat": now, "exp": now + 120},
        "not-the-real-shared-secret", algorithm="HS256",
    )

    app = mcp.http_app()
    async with _lifespan_started(app):
        with pytest.raises(Exception):
            async with Client(_transport(app, auth=forged_token)) as client:
                await client.call_tool("get_leave_balance", {"employee_no": "E1", "year": 2026})


@pytest.mark.asyncio
async def test_expired_service_credential_is_rejected():
    expired_token = mint_service_token(ttl_seconds=-60)

    app = mcp.http_app()
    async with _lifespan_started(app):
        with pytest.raises(Exception):
            async with Client(_transport(app, auth=expired_token)) as client:
                await client.call_tool("get_leave_balance", {"employee_no": "E1", "year": 2026})


@pytest.mark.asyncio
async def test_authorized_hrms_flow_still_works_end_to_end(monkeypatch):
    """Confirms the auth layer is purely additive: a real, correctly- authenticated call still reaches the real
    tool logic and gets the real result shape."""
    import app.leave_mcp.tools as leave_tools

    async def _fake_get_balance(client, employee_no, year):
        return {"category": "SUCCESS", "balances": [
            {"leave_type": "Casual Leave", "year": year, "granted": 12, "consumed": 2, "available": 10, "pending": 0},
        ]}

    monkeypatch.setattr(leave_tools.leave_query, "get_balance", _fake_get_balance)

    app = mcp.http_app()
    async with _lifespan_started(app):
        async with Client(_transport(app, auth=ServiceTokenAuth())) as client:
            result = await client.call_tool("get_leave_balance", {"employee_no": "E1", "year": 2026})

    assert result.data["category"] == "SUCCESS"
    assert result.data["balances"][0]["available"] == 10
