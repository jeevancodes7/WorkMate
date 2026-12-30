"""The one MCP connection used by all three agents and by analyze_hr_data. Opened on first use, reopened once if it has gone stale, and
bounded in both time and concurrency (see config.py)."""
from __future__ import annotations

import asyncio
import logging
import time

from typing import Any

from fastmcp import Client
from fastmcp.exceptions import McpError, ToolError

from app.config import MCP_CALL_CONCURRENCY_LIMIT, MCP_INIT_TIMEOUT_SECONDS, MCP_TOOL_CALL_TIMEOUT_SECONDS, MCPSERVER_URL
from libs.observability.correlation import get_correlation_id
from libs.service_auth import ServiceTokenAuth

logger = logging.getLogger("agentservice.agents.shared.mcp_client")

_client: Client | None = None
_client_cm = None
_lock = asyncio.Lock()

_call_semaphore = asyncio.Semaphore(MCP_CALL_CONCURRENCY_LIMIT)


async def get_client() -> Client:
    global _client, _client_cm
    async with _lock:
        if _client is None:
            client_cm = Client(
                MCPSERVER_URL,
                timeout=MCP_TOOL_CALL_TIMEOUT_SECONDS,
                init_timeout=MCP_INIT_TIMEOUT_SECONDS,
                # Proves to mcpservice that agentservice is calling (libs/service_auth.py).
                auth=ServiceTokenAuth(),
            )
            _client = await client_cm.__aenter__()
            _client_cm = client_cm
    return _client


async def _reset_client() -> None:
    global _client, _client_cm
    async with _lock:
        _client, _client_cm = None, None


async def call_tool(name: str, params: dict) -> object:
    """Every tool call goes through here: a limit on how many run at once, and
    one retry on a new connection if the cached one has gone stale."""
    queue_wait_start = time.monotonic()
    async with _call_semaphore:
        semaphore_wait_seconds = time.monotonic() - queue_wait_start
        call_started = time.monotonic()
        log_fields = {
            "correlation_id": get_correlation_id(), "tool_name": name, "dependency": "mcpservice",
            "semaphore_wait_ms": round(semaphore_wait_seconds * 1000, 1), "timeout_s": MCP_TOOL_CALL_TIMEOUT_SECONDS,
        }
        client = await get_client()
        try:
            result = await client.call_tool(name, params)
        except RuntimeError as exc:
            if "not connected" not in str(exc).lower():
                logger.warning(
                    "MCP call %s failed", name,
                    extra={**log_fields, "exception_type": type(exc).__name__,
                           "duration_ms": round((time.monotonic() - call_started) * 1000, 1)},
                )
                raise
            logger.warning("MCP client connection was stale, reconnecting and retrying %s once", name)
            await _reset_client()
            client = await get_client()
            try:
                result = await client.call_tool(name, params)
            except Exception as retry_exc:
                logger.warning(
                    "MCP call %s failed after stale-connection retry", name,
                    extra={**log_fields, "exception_type": type(retry_exc).__name__,
                           "duration_ms": round((time.monotonic() - call_started) * 1000, 1)},
                )
                raise
        except Exception as exc:
            logger.warning(
                "MCP call %s failed", name,
                extra={**log_fields, "exception_type": type(exc).__name__,
                       "duration_ms": round((time.monotonic() - call_started) * 1000, 1)},
            )
            raise

        logger.info(
            "MCP call %s completed", name,
            extra={**log_fields, "duration_ms": round((time.monotonic() - call_started) * 1000, 1)},
        )
        return result


async def close_client() -> None:
    global _client, _client_cm
    async with _lock:
        if _client_cm is not None:
            await _client_cm.__aexit__(None, None, None)
            _client_cm = None
            _client = None


class MCPServiceError(Exception):
    """mcpservice failed or timed out. Tools catch this and return a plain
    error result, so the LLM is told and the turn continues."""

    def __init__(self, message: str, *, is_timeout: bool = False) -> None:
        super().__init__(message)
        self.is_timeout = is_timeout


async def call(name: str, params: dict) -> Any:
    """One tool's result, with every failure raised as MCPServiceError."""
    try:
        return (await call_tool(name, params)).data
    except ToolError as exc:
        raise MCPServiceError(str(exc)) from exc
    except McpError as exc:  # what fastmcp raises for a timeout
        raise MCPServiceError(str(exc), is_timeout=True) from exc
