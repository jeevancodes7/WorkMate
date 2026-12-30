"""Regression guard: importing app.config must never require VAULT_ADDR/
VAULT_TOKEN or live Vault reachability — only calling get_database_url()
does."""
import importlib

import app.config as config


def test_import_config_succeeds_with_no_env_vars(monkeypatch):
    monkeypatch.delenv("VAULT_ADDR", raising=False)
    monkeypatch.delenv("VAULT_TOKEN", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("KEYCLOAK_ISSUER", raising=False)

    importlib.reload(config)  # forces the module body to re-execute

    assert config.KEYCLOAK_ISSUER is None
    assert callable(config.get_database_url)


def test_get_database_url_calls_get_postgres_url(monkeypatch):
    monkeypatch.setattr(config, "get_postgres_url", lambda path: "postgresql+asyncpg://x")
    config.get_database_url.cache_clear()

    assert config.get_database_url() == "postgresql+asyncpg://x"


def test_get_database_url_uses_the_confirmed_real_vault_path(monkeypatch):
    """Regression guard: 'workmate/platform' is confirmed NOT to exist in the real Vault (Aug 2026 developer
    guide) -- must read from workmate/databases instead."""
    captured = []

    def _fake_get_postgres_url(path):
        captured.append(path)
        return "postgresql+asyncpg://x"

    monkeypatch.setattr(config, "get_postgres_url", _fake_get_postgres_url)
    config.get_database_url.cache_clear()

    config.get_database_url()

    assert captured == ["workmate/databases"]
