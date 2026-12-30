"""Async SQLAlchemy engine/session setup for userservice's own database
(sessions + audit log). This is NOT the synced HR database — userservice never
touches employee/leave/attendance data directly."""
import asyncio
from functools import lru_cache

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_database_url


@lru_cache(maxsize=1)
def get_engine() -> AsyncEngine:
    return create_async_engine(get_database_url(), pool_pre_ping=True)


@lru_cache(maxsize=1)
def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(bind=get_engine(), expire_on_commit=False)


async def get_session() -> AsyncSession:
    """FastAPI dependency."""
    # The first call may ask Vault for the address. In a thread, so a slow Vault
    # can't hold up every other request, such as /authorize.
    sessionmaker = await asyncio.to_thread(get_sessionmaker)
    async with sessionmaker() as session:
        yield session