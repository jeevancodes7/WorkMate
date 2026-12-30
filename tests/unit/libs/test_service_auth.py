"""libs/service_auth.py -- service-to-service auth between agentservice and mcpservice."""
import asyncio
import time

import httpx
import pytest
from jose import jwt

from libs import service_auth


@pytest.fixture(autouse=True)
def _reset_secret_cache(monkeypatch):
    """`_get_service_secret` is `@lru_cache`d -- clear it between tests so
    each test's own env-var/Vault mock actually takes effect, same
    convention as test_secrets.py's client-singleton reset fixture."""
    service_auth._get_service_secret.cache_clear()
    monkeypatch.delenv("MCP_SERVICE_SECRET", raising=False)
    yield
    service_auth._get_service_secret.cache_clear()


def _verify(verifier, token: str):
    return asyncio.run(verifier.verify_token(token))


def _mint_with_secret(secret: str, ttl_seconds: int = 120) -> str:
    now = int(time.time())
    claims = {"iss": "agentservice", "aud": "mcpservice", "iat": now, "exp": now + ttl_seconds}
    return jwt.encode(claims, secret, algorithm="HS256")


def test_env_var_override_is_used_before_vault(monkeypatch):
    monkeypatch.setenv("MCP_SERVICE_SECRET", "env-secret")
    assert service_auth._get_service_secret() == "env-secret"


def test_falls_back_to_vault_when_env_var_absent(monkeypatch):
    monkeypatch.setattr(service_auth, "get_secret", lambda path, key: "vault-secret")
    assert service_auth._get_service_secret() == "vault-secret"


def test_authenticated_call_succeeds(monkeypatch):
    """The core happy path all three mcp_client.py files rely on: a token
    minted with the real (shared) secret verifies successfully against a
    verifier constructed with that same secret."""
    monkeypatch.setenv("MCP_SERVICE_SECRET", "shared-test-secret-value")
    service_auth._get_service_secret.cache_clear()

    token = service_auth.mint_service_token()
    verifier = service_auth.verify_service_token("shared-test-secret-value")

    result = _verify(verifier, token)

    assert result is not None
    assert result.claims["iss"] == "agentservice"
    assert result.claims["aud"] == "mcpservice"


def test_missing_or_garbage_token_is_rejected():
    """Mcpservice must reject a request with no valid Authorization header at all -- exercised at the
    FastMCP-integration level in tests/unit/mcpservice_server/test_mcp_server_auth.py; this is the unit-level
    equivalent."""
    verifier = service_auth.verify_service_token("some-secret")
    assert _verify(verifier, "not-a-real-jwt") is None


def test_invalid_signature_is_rejected():
    token_signed_with_wrong_secret = _mint_with_secret("wrong-secret")
    verifier = service_auth.verify_service_token("correct-secret")

    assert _verify(verifier, token_signed_with_wrong_secret) is None


def test_expired_token_is_rejected():
    token = _mint_with_secret("shared-secret", ttl_seconds=-10)
    verifier = service_auth.verify_service_token("shared-secret")

    assert _verify(verifier, token) is None


def test_service_token_auth_attaches_a_fresh_bearer_header_per_request(monkeypatch):
    """ServiceTokenAuth (attached to each domain's long-lived, cached fastmcp.Client) must mint a NEW token on
    every request, not freeze one string for the client's whole connection lifetime."""
    monkeypatch.setenv("MCP_SERVICE_SECRET", "auth-flow-secret")
    service_auth._get_service_secret.cache_clear()

    auth = service_auth.ServiceTokenAuth()

    request1 = httpx.Request("POST", "http://mcpservice.internal/mcp")
    next(auth.auth_flow(request1))
    first_header = request1.headers["Authorization"]

    time.sleep(1.01)  # iat/exp granularity is whole seconds -- ensure a genuinely different token

    request2 = httpx.Request("POST", "http://mcpservice.internal/mcp")
    next(auth.auth_flow(request2))
    second_header = request2.headers["Authorization"]

    assert first_header.startswith("Bearer ")
    assert first_header != second_header  # a fresh token each time, not cached/reused
