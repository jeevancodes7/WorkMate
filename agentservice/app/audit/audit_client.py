"""Audit client for the Employee (and future Leave/Attendance) agents. Calls userservice's audit endpoints: POST
/audit (create, PENDING) and PATCH /audit/{id} (complete, exactly once -- enforced server-side by a DB trigger)."""
import logging
from contextlib import asynccontextmanager
from typing import Any, Optional

import httpx

from app.config import USERSERVICE_URL

logger = logging.getLogger("agentservice.audit")


async def create_audit(**fields: Any) -> int:
    """POST /audit. fields should include user_id, employee_id_queried,
    correlation_id, prompt -- authorization_result defaults to "PENDING"
    server-side if not supplied."""
    async with httpx.AsyncClient(base_url=USERSERVICE_URL, timeout=5.0) as client:
        resp = await client.post("/audit", json=fields)
        resp.raise_for_status()
        return resp.json()["audit_id"]


async def open_audit(state: dict) -> Optional[int]:
    """This turn's audit record, created if there isn't one yet. None if it can't be created: the user still
    gets an answer."""
    if state.get("audit_id") is not None:
        return state["audit_id"]
    try:
        return await create_audit(
            user_id=state.get("user_id") or "", employee_id_queried=None,
            correlation_id=state.get("correlation_id") or "", prompt=state.get("raw_prompt") or "",
            authorization_result="PENDING", source_system="agentservice")
    except httpx.HTTPError:
        logger.warning("failed to create PENDING audit record", exc_info=True)
        return None


async def _complete(audit_id: int, **fields: Any) -> None:
    """Best-effort."""
    try:
        async with httpx.AsyncClient(base_url=USERSERVICE_URL, timeout=5.0) as client:
            resp = await client.patch(f"/audit/{audit_id}", json=fields)
            resp.raise_for_status()
    except httpx.HTTPError:
        logger.warning("failed to complete audit record %s", audit_id, exc_info=True)


class AuditHandle:
    """Accumulates fields to PATCH onto the audit record at the end of the
    `completing_audit()` block. `audit.response_category = "A"`-style
    attribute assignment writes into the accumulated fields dict."""

    def __init__(self, audit_id: int, **base_fields: Any):
        object.__setattr__(self, "audit_id", audit_id)
        object.__setattr__(self, "fields", dict(base_fields))

    def __setattr__(self, name: str, value: Any) -> None:
        self.fields[name] = value

    def __getattr__(self, name: str) -> Any:
        return self.fields.get(name)


@asynccontextmanager
async def completing_audit(audit_id: int, **base_fields: Any):
    """Wraps the ALLOWED path (Steps 5-7). Guarantees completion in a
    finally -- even on exception, marks the record ERROR/UNVERIFIED if the
    caller never set an explicit category."""
    audit = AuditHandle(audit_id, **base_fields)
    try:
        yield audit
    except Exception:
        audit.fields.setdefault("response_category", "E")
        audit.fields["response_status"] = "ERROR"
        audit.fields["ai_confidence_status"] = "UNVERIFIED"
        raise
    finally:
        await _complete(audit_id, **audit.fields)


async def audit_blocked(audit_id: int, **fields: Any) -> None:
    """Instantaneous, same shape as audit_denial() -- called the moment graph.py's input_guard_node flags a
    request (SAD Section 7's "Monitoring and audit" row: flagged attempts are logged regardless of whether the
    attempt succeeded)."""
    fields.setdefault("response_category", "E")
    fields.setdefault("authorization_result", "BLOCKED")
    fields.setdefault("ai_confidence_status", "VERIFIED")
    fields.setdefault("escalation_status", "NONE")
    await _complete(audit_id, **fields)