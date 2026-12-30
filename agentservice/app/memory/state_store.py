"""Backing store adapter for orchestrator/state.py's LangGraph checkpoints."""
from __future__ import annotations

import asyncio

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

from app.config import get_database_url

_saver: AsyncPostgresSaver | None = None
_saver_cm = None
_lock = asyncio.Lock()


def _to_psycopg_dsn(url: str) -> str:
    """Also appends a short libpq connect_timeout -- confirmed via live testing that an unreachable Postgres
    host."""
    dsn = url.replace("postgresql+asyncpg://", "postgresql://")
    separator = "&" if "?" in dsn else "?"
    return f"{dsn}{separator}connect_timeout=5"


async def get_checkpointer() -> AsyncPostgresSaver:
    global _saver, _saver_cm
    async with _lock:
        if _saver is None:
            saver_cm = AsyncPostgresSaver.from_conn_string(_to_psycopg_dsn(get_database_url()))
            _saver = await saver_cm.__aenter__()
            await _saver.setup()
            _saver_cm = saver_cm
    return _saver


async def close_checkpointer() -> None:
    """Closes the context manager get_checkpointer() opened and never exited -- own the shutdown half of that
    lifecycle here, called from main.py's lifespan teardown."""
    global _saver, _saver_cm
    async with _lock:
        if _saver_cm is not None:
            await _saver_cm.__aexit__(None, None, None)
            _saver_cm = None
            _saver = None
