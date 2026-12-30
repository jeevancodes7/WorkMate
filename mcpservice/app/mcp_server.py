"""mcpservice's real MCP server (SRS §12.22 GET-only capabilities exposed as MCP tools instead of REST routes
over a direct DB connection) -- this is now mcpservice's one and only entrypoint."""
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.analytics_mcp import tools as analytics_mcp
from app.attendance_mcp import tools as attendance_mcp
from app.leave_mcp import tools as leave_mcp
from app.observability.setup import init_observability
from app.user_mcp import tools as user_mcp
from fastmcp import FastMCP

from libs.service_auth import verify_service_token

init_observability()

# Confirmed live 2026-09-18: this server previously had no auth=, so every tool executed unconditionally for any
# caller who could reach this port, using this service's own live GreytHR credential.
mcp = FastMCP("mcpservice", auth=verify_service_token())


@mcp.custom_route("/health", methods=["GET"])
async def health(request: Request) -> JSONResponse:
    """Liveness/readiness endpoint, ported from the old app/api/routes/health.py."""
    return JSONResponse({"status": "ok", "service": "mcpservice"})


user_mcp.register(mcp)
leave_mcp.register(mcp)
attendance_mcp.register(mcp)
analytics_mcp.register(mcp)


if __name__ == "__main__":
    # Port 8000 matches the Dockerfile's EXPOSE/docker-compose's container port mapping (the old FastAPI app's
    # port).
    import os

    mcp.run(transport="http", host="0.0.0.0", port=int(os.getenv("MCP_SERVER_PORT", "8000")))
