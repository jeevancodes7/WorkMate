"""audit_repository.py -- insert_pending()/mark_complete() against a mocked
AsyncSession. No real Postgres needed; the trigger's actual enforcement of
"COMPLETE rows are immutable" is integration-only (flagged, not tested here)."""
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.repositories import audit_repository


@pytest.mark.asyncio
async def test_insert_pending_returns_new_id_and_commits():
    session = AsyncMock()
    result = MagicMock()
    result.scalar_one.return_value = 42
    session.execute.return_value = result

    audit_id = await audit_repository.insert_pending(
        session, user_id="U1", correlation_id="C1", authorization_result="PENDING",
    )

    assert audit_id == 42
    session.execute.assert_awaited_once()
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_mark_complete_returns_true_on_single_row_update():
    session = AsyncMock()
    result = MagicMock()
    result.rowcount = 1
    session.execute.return_value = result

    ok = await audit_repository.mark_complete(session, 42, response_category="A")

    assert ok is True
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_mark_complete_returns_false_when_no_row_matched():
    """Covers both 'already COMPLETE' and 'no such id' -- the WHERE
    status='PENDING' guard means either case yields rowcount == 0."""
    session = AsyncMock()
    result = MagicMock()
    result.rowcount = 0
    session.execute.return_value = result

    ok = await audit_repository.mark_complete(session, 42, response_category="A")

    assert ok is False