"""A genuine MCP-call TIMEOUT raises fastmcp.exceptions.McpError (re-exported from mcp.shared.exceptions), NOT
fastmcp.exceptions.ToolError."""
from mcp.shared.exceptions import McpError as RealMcpError
from mcp.types import ErrorData

import pytest

from app.agents.attendance import tools as attendance_tools
from app.agents.employee import tools as employee_tools
from app.agents.employee import tool_calling_tools
from app.agents.leave import tools as leave_tools
from app.agents.shared import mcp_client
from fastmcp.exceptions import ToolError


def _mcp_error(message: str = "request timed out") -> RealMcpError:
    return RealMcpError(ErrorData(code=-1, message=message))


CALLER = {"employee_id": "WMI901", "role": "employee", "department": "Software Development"}


@pytest.mark.asyncio
async def test_employee_get_employee_profile_wraps_mcperror_as_timeout(monkeypatch):
    async def _call_tool(name, params):
        raise _mcp_error()

    monkeypatch.setattr(mcp_client, "call_tool", _call_tool)

    with pytest.raises(mcp_client.MCPServiceError) as exc_info:
        await employee_tools.get_employee_profile("WMI901")

    assert exc_info.value.is_timeout is True


@pytest.mark.asyncio
async def test_employee_search_employees_wraps_mcperror_as_timeout(monkeypatch):
    async def _call_tool(name, params):
        raise _mcp_error()

    monkeypatch.setattr(mcp_client, "call_tool", _call_tool)

    with pytest.raises(mcp_client.MCPServiceError) as exc_info:
        await employee_tools.search_employees(name="a")

    assert exc_info.value.is_timeout is True


@pytest.mark.asyncio
async def test_employee_toolerror_still_wraps_with_is_timeout_false(monkeypatch):
    """Regression: the existing ToolError path must be completely
    unaffected -- same MCPServiceError, is_timeout defaults False."""
    async def _call_tool(name, params):
        raise ToolError("mcp tool returned an error")

    monkeypatch.setattr(mcp_client, "call_tool", _call_tool)

    with pytest.raises(mcp_client.MCPServiceError) as exc_info:
        await employee_tools.get_employee_profile("WMI901")

    assert exc_info.value.is_timeout is False


@pytest.mark.asyncio
async def test_leave_call_wraps_mcperror_as_timeout(monkeypatch):
    async def _call_tool(name, params):
        raise _mcp_error()

    monkeypatch.setattr(mcp_client, "call_tool", _call_tool)

    with pytest.raises(mcp_client.MCPServiceError) as exc_info:
        await leave_tools.get_leave_balance("WMI901", 2026)

    assert exc_info.value.is_timeout is True


@pytest.mark.asyncio
async def test_leave_toolerror_still_wraps_with_is_timeout_false(monkeypatch):
    async def _call_tool(name, params):
        raise ToolError("mcp tool returned an error")

    monkeypatch.setattr(mcp_client, "call_tool", _call_tool)

    with pytest.raises(mcp_client.MCPServiceError) as exc_info:
        await leave_tools.get_leave_balance("WMI901", 2026)

    assert exc_info.value.is_timeout is False


@pytest.mark.asyncio
async def test_attendance_call_wraps_mcperror_as_timeout(monkeypatch):
    async def _call_tool(name, params):
        raise _mcp_error()

    monkeypatch.setattr(mcp_client, "call_tool", _call_tool)

    with pytest.raises(mcp_client.MCPServiceError) as exc_info:
        await attendance_tools.get_daily_attendance("WMI901", "2026-09-12")

    assert exc_info.value.is_timeout is True


@pytest.mark.asyncio
async def test_attendance_toolerror_still_wraps_with_is_timeout_false(monkeypatch):
    async def _call_tool(name, params):
        raise ToolError("mcp tool returned an error")

    monkeypatch.setattr(mcp_client, "call_tool", _call_tool)

    with pytest.raises(mcp_client.MCPServiceError) as exc_info:
        await attendance_tools.get_daily_attendance("WMI901", "2026-09-12")

    assert exc_info.value.is_timeout is False


@pytest.mark.asyncio
async def test_verification_failed_path_reached_identically_for_mcperror(monkeypatch):
    """tool_calling_tools.py's authorization path (_authorize_target) must reach the SAME fail-closed
    `verification_failed: True` outcome whether the underlying MCP failure was a ToolError or an McpError."""
    async def _call_tool(name, params):
        raise _mcp_error()

    monkeypatch.setattr(mcp_client, "call_tool", _call_tool)

    result = await tool_calling_tools.get_employee_profile("WMI464", caller=CALLER, token="tok")

    assert result.get("error") == tool_calling_tools._denial_message({"verification_failed": True})
