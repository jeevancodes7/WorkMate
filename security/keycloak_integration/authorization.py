"""Consolidated authorization module — Phase 1 scope only."""
import asyncio
import logging
import os
import time
from typing import Any, TypedDict

import httpx
from jose import jwt
from jose.exceptions import JWTError

from libs import synthetic_org
from security.keycloak_integration.roles import Role

logger = logging.getLogger("security.keycloak_integration.authorization")

KEYCLOAK_ISSUER = os.getenv("KEYCLOAK_ISSUER")
KEYCLOAK_JWKS_URI = os.getenv("KEYCLOAK_JWKS_URI")
JWKS_CACHE_TTL_SECONDS = int(os.getenv("JWKS_CACHE_TTL_SECONDS", "300"))

# POC only: no login. The bearer value is just the synthetic employee number
# being viewed as, so ANYONE can act as anyone. Never use with real data.
DEMO_MODE = os.getenv("DEMO_MODE", "false").lower() == "true"

HIGHLY_CONFIDENTIAL_FIELDS = {
    "bank_account",
    "salary",
    "compensation",
}

# Static allow-list of Internal/Confidential employee fields (BR-EI-003..007 scope decisions, not field-level
# filtering — HIGHLY_CONFIDENTIAL_FIELDS above always wins regardless).
EMPLOYEE_DATA_ALLOWED_FIELDS = {
    "employee_id",
    "name",
    "designation",
    "department",
    "cost_centre",
    "reporting_manager_id",
    "joining_date",
    "employment_status",
    "office_location",
    "pf_esi",
    "visa_details",
    "family_members",
    # get_employee_profile genuinely retrieves all of these.
    "official_email",
    "gender",
    "birthday",
    "manager_name",
    "manager_email",
    "skip_level_manager_id",
    "skip_level_manager_name",
}


class HierarchyContext(TypedDict):
    target_department: str | None
    target_cost_centre: str | None
    manager_chain: list[str]


class TokenValidationError(Exception):
    """Invalid/expired/malformed token or disallowed role claim. Callers must
    translate this into HTTP 401 (authentication failure), never 403."""


_jwks_cache: dict[str, Any] | None = None
_jwks_fetched_at: float = 0.0
_jwks_lock = asyncio.Lock()


async def _get_jwks() -> dict[str, Any]:
    global _jwks_cache, _jwks_fetched_at
    now = time.monotonic()
    if _jwks_cache is not None and (now - _jwks_fetched_at) < JWKS_CACHE_TTL_SECONDS:
        return _jwks_cache
    async with _jwks_lock:
        now = time.monotonic()
        if _jwks_cache is not None and (now - _jwks_fetched_at) < JWKS_CACHE_TTL_SECONDS:
            return _jwks_cache
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(KEYCLOAK_JWKS_URI)
                resp.raise_for_status()
                fetched = resp.json()
        except httpx.HTTPError as exc:
            if _jwks_cache is not None:
                return _jwks_cache  # bounded resiliency: serve stale keys rather than hard-fail
            raise TokenValidationError(f"could not fetch JWKS: {exc}") from exc
        _jwks_cache = fetched
        _jwks_fetched_at = now
    return _jwks_cache


def _demo_claims(employee_no: str) -> dict[str, Any]:
    person = synthetic_org.by_employee_no().get(employee_no.strip().upper())
    if person is None:
        raise TokenValidationError("unknown demo employee")
    return {
        "role": person.role, "employee_id": person.employee_no, "department": person.department,
        "cost_centre": f"CC-{person.department}", "reporting_manager_id": person.manager_no,
    }


async def verify_jwt_signature(token: str) -> dict[str, Any]:
    """Verify `token`'s signature against Keycloak's JWKS endpoint and check expiry."""
    if DEMO_MODE:
        return _demo_claims(token)
    jwks = await _get_jwks()
    try:
        claims = jwt.decode(
            token,
            jwks,
            algorithms=["RS256"],
            issuer=KEYCLOAK_ISSUER,
            options={"verify_aud": False},  # no audience/client_id config exists yet (Week 2+)
        )
    except JWTError as exc:
        raise TokenValidationError(str(exc)) from exc

    # Role comes from Keycloak's REALM roles (realm_access.roles), not a custom top-level "role" claim.
    realm_roles = set(claims.get("realm_access", {}).get("roles", []))
    matched_roles = realm_roles & Role.values()
    if len(matched_roles) != 1:
        raise TokenValidationError(f"disallowed role claim: expected exactly one of {Role.values()}, got {matched_roles!r}")
    role_value = matched_roles.pop()

    return {
        "role": role_value,
        "employee_id": claims.get("employee_id"),
        "department": claims.get("department"),
        "cost_centre": claims.get("cost_centre"),
        "reporting_manager_id": claims.get("reporting_manager_id"),
    }


def filter_confidential_fields(record: dict[str, Any], claims: dict[str, Any]) -> dict[str, Any]:
    """Return `record` with every key in HIGHLY_CONFIDENTIAL_FIELDS removed.
    `claims` is accepted for future use (explicit per-field policy overrides)
    but Phase 1 applies the same strip unconditionally, per BR-EI-008."""
    return {k: v for k, v in record.items() if k not in HIGHLY_CONFIDENTIAL_FIELDS}


def _scope_own(claims: dict[str, Any], target_employee_no: str) -> bool:
    """OWN: target is literally the authenticated caller."""
    return target_employee_no == claims.get("employee_id")


def _scope_team(claims: dict[str, Any], hierarchy_context: dict[str, Any] | None) -> bool:
    """TEAM: target is within the caller's own authorized direct/indirect- report hierarchy -- the caller
    appears somewhere in the TARGET's own upward manager_chain (i.e. the caller is that target's manager, or
    skip-level manager, etc.)."""
    if hierarchy_context is None:
        return False
    return claims.get("employee_id") in hierarchy_context.get("manager_chain", [])


def _scope_department(claims: dict[str, Any], hierarchy_context: dict[str, Any] | None) -> bool:
    """DEPARTMENT: target's recorded department matches the caller's own claimed department."""
    if hierarchy_context is None:
        return False
    return hierarchy_context.get("target_department") == claims.get("department")


def _scope_organization(claims: dict[str, Any]) -> bool:
    """ORGANIZATION: any employee, company-wide."""
    return True


# Authoritative role -> applicable scope set, matching agentservice/app/agents/employee/policies.py's
# EMPLOYEE_ACCESS_SCOPE exactly.
_ROLE_SCOPES: dict[str, frozenset[str]] = {
    Role.EMPLOYEE.value: frozenset({"own"}),
    Role.MANAGER.value: frozenset({"own", "team"}),
    Role.HOD.value: frozenset({"own", "team"}),
    Role.HR.value: frozenset({"own", "team", "department", "organization"}),
    Role.EXECUTIVE.value: frozenset({"own", "team", "department", "organization"}),
}


def is_target_in_scope(
    claims: dict[str, Any],
    target_employee_no: str | None,
    hierarchy_context: dict[str, Any] | None,
) -> bool:
    """RBAC + reporting-hierarchy scope check (BR-EI-003..007). Pure function — no DB/HTTP calls."""
    if target_employee_no is None:
        # Identity-verification-only call (e.g. chat.py's session-bootstrap /authorize with no target at all,
        # just re-validating the token and reading back who it belongs to).
        return True

    role = claims.get("role")
    applicable_scopes = _ROLE_SCOPES.get(role, frozenset())

    own_result = "own" in applicable_scopes and _scope_own(claims, target_employee_no)
    org_result = "organization" in applicable_scopes and _scope_organization(claims)
    team_result = "team" in applicable_scopes and _scope_team(claims, hierarchy_context)
    dept_result = "department" in applicable_scopes and _scope_department(claims, hierarchy_context)
    decision = own_result or org_result or team_result or dept_result

    if own_result:
        return True
    if org_result:
        return True
    if team_result:
        return True
    if dept_result:
        return True
    return False


async def authorize_and_filter(
    token: str,
    target_employee_no: str | None = None,
    hierarchy_context: dict[str, Any] | None = None,
    record: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The single call site agentservice/mcpservice use per request: 1) re-verify the token, 2) check row-level
    scope, 3) if allowed and a record was supplied, filter it."""
    claims = await verify_jwt_signature(token)
    allowed = is_target_in_scope(claims, target_employee_no, hierarchy_context)
    if not allowed:
        return {"claims": claims, "allowed": False, "allowed_fields": None, "record": None}

    allowed_fields = sorted(EMPLOYEE_DATA_ALLOWED_FIELDS)
    filtered = filter_confidential_fields(record, claims) if record is not None else None
    return {"claims": claims, "allowed": True, "allowed_fields": allowed_fields, "record": filtered}
