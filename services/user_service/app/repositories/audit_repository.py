"""DB access for audit records."""
from typing import Any

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import audit_log


async def insert_pending(session: AsyncSession, **fields: Any) -> int:
    result = await session.execute(
        audit_log.insert().values(status="PENDING", **fields).returning(audit_log.c.id)
    )
    await session.commit()
    return result.scalar_one()


async def mark_complete(session: AsyncSession, audit_id: int, **fields: Any) -> bool:
    result = await session.execute(
        update(audit_log)
        .where(audit_log.c.id == audit_id, audit_log.c.status == "PENDING")
        .values(status="COMPLETE", **fields)
    )
    await session.commit()
    return result.rowcount == 1