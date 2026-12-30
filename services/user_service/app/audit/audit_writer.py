"""Writes audit records to PostgreSQL, two-phase: a PENDING row is created at request-entry, then transitioned
to COMPLETE exactly once."""
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories import audit_repository


async def write(session: AsyncSession, record: dict[str, Any]) -> int:
    """Creates a new PENDING audit row. Returns the new audit_id."""
    return await audit_repository.insert_pending(session, **record)


async def complete(session: AsyncSession, audit_id: int, **fields: Any) -> bool:
    """Transitions an existing PENDING row to COMPLETE exactly once."""
    return await audit_repository.mark_complete(session, audit_id, **fields)