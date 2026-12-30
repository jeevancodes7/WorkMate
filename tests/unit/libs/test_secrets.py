"""libs/secrets.py — get_secret()/_get_client() with hvac.Client mocked, no
real Vault needed."""
from unittest.mock import MagicMock

import pytest

from libs import secrets


@pytest.fixture(autouse=True)
def _reset_client_singleton(monkeypatch):
    monkeypatch.setattr(secrets, "_client", None)
    monkeypatch.setenv("VAULT_ADDR", "http://vault.example.internal:8200")
    monkeypatch.setenv("VAULT_TOKEN", "dummy-token")
    yield
    secrets._client = None


def test_get_secret_returns_value_from_kv_v2(monkeypatch):
    fake_client = MagicMock()
    fake_client.secrets.kv.v2.read_secret_version.return_value = {
        "data": {"data": {"DATABASE_URL": "postgresql+asyncpg://user:pass@host/db"}}
    }
    monkeypatch.setattr(secrets.hvac, "Client", MagicMock(return_value=fake_client))

    value = secrets.get_secret("workmate/platform", "DATABASE_URL")

    assert value == "postgresql+asyncpg://user:pass@host/db"
    fake_client.secrets.kv.v2.read_secret_version.assert_called_once_with(
        path="workmate/platform", mount_point="secret"
    )


def test_get_client_is_a_singleton(monkeypatch):
    ctor = MagicMock(return_value=MagicMock())
    monkeypatch.setattr(secrets.hvac, "Client", ctor)

    secrets._get_client()
    secrets._get_client()

    assert ctor.call_count == 1


def _fake_client_for(data: dict):
    fake_client = MagicMock()
    fake_client.secrets.kv.v2.read_secret_version.return_value = {"data": {"data": data}}
    return fake_client


def test_get_postgres_url_rebuilds_correct_uri_with_unescaped_hash_in_password(monkeypatch):
    """Regression guard for a real bug confirmed via live testing: the raw POSTGRES_URL secret contains an
    unescaped '#' in the password."""
    monkeypatch.setattr(secrets.hvac, "Client", MagicMock(return_value=_fake_client_for({
        "POSTGRES_URL": "postgresql://db_admin:Pass#word1@192.0.2.10:5432/workmate",
        "POSTGRES_HOST": "192.0.2.10",
        "POSTGRES_PORT": "5432",
        "POSTGRES_DB": "workmate",
    })))

    url = secrets.get_postgres_url("workmate/databases")

    assert url == "postgresql+asyncpg://db_admin:Pass%23word1@192.0.2.10:5432/workmate"


def test_get_postgres_url_adds_asyncpg_scheme_even_without_special_characters(monkeypatch):
    """Confirms the scheme fix applies even when the password has no special
    characters needing escaping -- the raw secret's scheme is bare
    "postgresql://", which SQLAlchemy's create_async_engine() can't use."""
    monkeypatch.setattr(secrets.hvac, "Client", MagicMock(return_value=_fake_client_for({
        "POSTGRES_URL": "postgresql://plainuser:plainpass@192.0.2.10:5432/workmate",
        "POSTGRES_HOST": "192.0.2.10",
        "POSTGRES_PORT": "5432",
        "POSTGRES_DB": "workmate",
    })))

    url = secrets.get_postgres_url("workmate/databases")

    assert url == "postgresql+asyncpg://plainuser:plainpass@192.0.2.10:5432/workmate"


def test_an_unreachable_vault_is_not_asked_again_straight_away(monkeypatch):
    calls = []

    def _refused(**_):
        calls.append(1)
        raise OSError("connection timed out")

    client = MagicMock()
    client.secrets.kv.v2.read_secret_version.side_effect = _refused
    monkeypatch.setattr(secrets, "_get_client", lambda: client)
    monkeypatch.setattr(secrets, "_unreachable_until", 0.0)
    for _ in range(3):
        with pytest.raises(OSError):
            secrets.get_secret("workmate/llm", "KEY")
    assert len(calls) == 1
