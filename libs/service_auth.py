"""Service-to-service authentication between agentservice and mcpservice."""
from __future__ import annotations

import logging
import os
import time
from functools import lru_cache
from typing import Optional

import httpx

from libs.secrets import get_secret

logger = logging.getLogger("libs.service_auth")

_SERVICE_ISSUER = "agentservice"
_SERVICE_AUDIENCE = "mcpservice"


@lru_cache(maxsize=1)
def _get_service_secret() -> str:
    """Local-dev env-var override checked first, else Vault -- same override-then-Vault convention
    app/config.py's get_database_url() already uses."""
    env_override = os.getenv("MCP_SERVICE_SECRET")
    if env_override:
        return env_override
    return get_secret("workmate/platform", "MCP_SERVICE_SECRET")


def mint_service_token(*, ttl_seconds: int = 120) -> str:
    """A fresh, short-lived HS256 JWT proving "this call came from agentservice" -- minted new on every call."""
    from jose import jwt as jose_jwt

    now = int(time.time())
    claims = {
        "iss": _SERVICE_ISSUER,
        "aud": _SERVICE_AUDIENCE,
        "iat": now,
        "exp": now + ttl_seconds,
    }
    return jose_jwt.encode(claims, _get_service_secret(), algorithm="HS256")


class ServiceTokenAuth(httpx.Auth):
    """Attached as `auth=` on each domain's long-lived, cached `fastmcp.Client(...)` singleton (see
    agents/{employee,leave,attendance}/ mcp_client.py) -- deliberately an httpx.Auth subclass, not a static
    bearer string."""

    def auth_flow(self, request: httpx.Request):
        request.headers["Authorization"] = f"Bearer {mint_service_token()}"
        yield request


def verify_service_token(secret: Optional[str] = None):
    """mcpservice-side wiring: `FastMCP("mcpservice", auth=verify_service_token(...), ...)`."""
    from fastmcp.server.auth.providers.jwt import JWTVerifier

    return JWTVerifier(
        public_key=secret if secret is not None else _get_service_secret(),
        algorithm="HS256",
        issuer=_SERVICE_ISSUER,
        audience=_SERVICE_AUDIENCE,
    )
