"""memory/state_store.py -- get_checkpointer()/close_checkpointer() lifecycle, with AsyncPostgresSaver mocked
(no real Postgres needed)."""
import pytest

from app.memory import state_store


@pytest.fixture(autouse=True)
def _reset_globals():
    state_store._saver = None
    state_store._saver_cm = None
    yield
    state_store._saver = None
    state_store._saver_cm = None


class _FakeSaver:
    async def setup(self):
        pass


class _FakeSaverCM:
    def __init__(self):
        self.entered = False
        self.exited = False
        self._saver = _FakeSaver()

    async def __aenter__(self):
        self.entered = True
        return self._saver

    async def __aexit__(self, *exc_info):
        self.exited = True


@pytest.mark.asyncio
async def test_get_checkpointer_is_a_lazy_singleton(monkeypatch):
    fake_cm = _FakeSaverCM()
    monkeypatch.setattr(state_store, "get_database_url", lambda: "postgresql+asyncpg://x")
    monkeypatch.setattr(
        state_store.AsyncPostgresSaver, "from_conn_string", lambda dsn: fake_cm,
    )

    first = await state_store.get_checkpointer()
    second = await state_store.get_checkpointer()

    assert first is second
    assert fake_cm.entered is True


@pytest.mark.asyncio
async def test_close_checkpointer_exits_the_context_manager(monkeypatch):
    fake_cm = _FakeSaverCM()
    monkeypatch.setattr(state_store, "get_database_url", lambda: "postgresql+asyncpg://x")
    monkeypatch.setattr(
        state_store.AsyncPostgresSaver, "from_conn_string", lambda dsn: fake_cm,
    )

    await state_store.get_checkpointer()
    await state_store.close_checkpointer()

    assert fake_cm.exited is True
    assert state_store._saver is None
    assert state_store._saver_cm is None


@pytest.mark.asyncio
async def test_close_checkpointer_is_safe_when_never_opened():
    await state_store.close_checkpointer()  # must not raise


@pytest.mark.asyncio
async def test_to_psycopg_dsn_strips_asyncpg_driver():
    assert state_store._to_psycopg_dsn("postgresql+asyncpg://u:p@h/db") == "postgresql://u:p@h/db?connect_timeout=5"


@pytest.mark.asyncio
async def test_to_psycopg_dsn_appends_connect_timeout_so_an_unreachable_host_fails_fast():
    """Regression guard for a real issue confirmed via live testing: an unreachable Postgres host otherwise
    hangs the OS-level TCP connect for a very long time with no explicit limit."""
    assert "connect_timeout=5" in state_store._to_psycopg_dsn("postgresql+asyncpg://u:p@h/db")


@pytest.mark.asyncio
async def test_to_psycopg_dsn_appends_connect_timeout_with_ampersand_if_query_already_present():
    dsn = state_store._to_psycopg_dsn("postgresql+asyncpg://u:p@h/db?sslmode=require")
    assert dsn == "postgresql://u:p@h/db?sslmode=require&connect_timeout=5"
