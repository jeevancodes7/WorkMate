"""Who may see whose records: the one implementation all three agents use."""
from __future__ import annotations

import logging
from contextvars import ContextVar
from typing import Any, Optional, TypedDict

import httpx

from app.agents.shared import mcp_client
from app.agents.shared.mcp_client import MCPServiceError
from app.config import USERSERVICE_URL

logger = logging.getLogger("agentservice.agents.access")

ORG_WIDE_ROLES = {"hr", "executive"}


class Caller(TypedDict):
    employee_id: str
    role: Optional[str]
    department: Optional[str]


async def authorize(target_employee_no: Optional[str], hierarchy_context: Optional[dict], token: Optional[str]) -> dict[str, Any]:
    """userservice's decision. verification_failed means the check itself
    failed (worth retrying), as opposed to a real "not allowed"."""
    denied = {"claims": {}, "allowed": False, "allowed_fields": None, "record": None}
    try:
        async with httpx.AsyncClient(base_url=USERSERVICE_URL, timeout=10.0) as client:
            resp = await client.post(
                "/authorize", json={"target_employee_no": target_employee_no, "hierarchy_context": hierarchy_context},
                headers={"Authorization": f"Bearer {token}"} if token else {})
            resp.raise_for_status()
            return resp.json()
    except httpx.HTTPStatusError as exc:
        logger.warning("authorize call failed; denying (fail closed): %s", exc.response.text)
        return {**denied, "verification_failed": exc.response.status_code != 401}
    except httpx.HTTPError:
        logger.warning("authorize call failed; denying (fail closed)", exc_info=True)
        return {**denied, "verification_failed": True}


def shape_hierarchy(entry: Optional[dict]) -> Optional[dict]:
    """The part of a hierarchy lookup that /authorize needs; None if there is none."""
    if not entry:
        return None
    return {"target_department": entry.get("target_department"), "target_cost_centre": entry.get("target_cost_centre"),
            "manager_chain": entry.get("manager_chain", [])}


async def get_bulk_hierarchy_context(employee_nos: list[str], token: Optional[str] = None) -> dict:
    """Departments and managers for several employees in one lookup."""
    return await mcp_client.call("get_bulk_hierarchy_context", {"employee_nos": employee_nos})


# Lookups already made this turn. A ContextVar, so turns running at the same
# time for different people never see each other's.
_hierarchy_cache: ContextVar[Optional[dict]] = ContextVar("hierarchy_cache", default=None)


def reset_hierarchy_cache() -> None:
    """Call at the start of every turn."""
    _hierarchy_cache.set({})


async def resolve_hierarchy(target: str, token: Optional[str]) -> Optional[dict]:
    cache = _hierarchy_cache.get()
    needle = target.strip().upper()
    if cache is not None and needle in cache:
        return cache[needle]
    try:
        bulk = await get_bulk_hierarchy_context([target], token=token)
        value = shape_hierarchy(bulk.get("results", {}).get(needle))
    except MCPServiceError:
        value = None
    if cache is not None:
        cache[needle] = value
    return value


async def prefetch_hierarchy(caller: Caller, token: Optional[str], targets: list[str]) -> None:
    """Looks up everyone named in one batch of tool calls together, so each
    call then finds its answer in the cache."""
    cache = _hierarchy_cache.get()
    if cache is None:
        return
    self_id = (caller.get("employee_id") or "").strip().upper()
    to_fetch = [t for t in {t.strip().upper() for t in targets if t} if t != self_id and t not in cache]
    if not to_fetch:
        return
    try:
        results = (await get_bulk_hierarchy_context(to_fetch, token=token)).get("results", {})
    except MCPServiceError:
        results = {}
    for needle in to_fetch:
        cache[needle] = shape_hierarchy(results.get(needle))


async def resolve_target(caller: Caller, token: Optional[str], employee_no: Optional[str]) -> tuple[Optional[str], Optional[dict]]:
    """(employee_no, error), exactly one of them None. Yourself is always
    allowed. A refusal reads the same as "no such employee", so it can't be used
    to find out who exists."""
    if not employee_no or employee_no == caller["employee_id"]:
        return caller["employee_id"], None
    auth = await authorize(employee_no, await resolve_hierarchy(employee_no, token), token)
    if not auth.get("allowed"):
        return None, {"error": "no records found for that employee"}
    return employee_no, None


def resolve_department_scope(role: Optional[str], department: Optional[str]) -> tuple[Optional[str], bool]:
    """(department, allowed) for a question about a department, or about every department if none is named
    (None)."""
    return (department, True) if role in ORG_WIDE_ROLES else (None, False)


def attach_names(entries: Optional[list[dict]], team_members: list[dict]) -> None:
    """Adds each entry's employee name from a directory already fetched."""
    names = {r["employee_id"]: r.get("name") for r in team_members}
    for entry in entries or []:
        entry["name"] = names.get(entry.get("employee_no"))
