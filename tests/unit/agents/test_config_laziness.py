"""Regression guard: importing app.config must never require VAULT_ADDR/
VAULT_TOKEN or live Vault reachability -- only calling get_toolcalling_llm_config() does.
Mirrors userservice's/mcpservice's own test_config_laziness.py pattern."""
import importlib

import app.config as config


def test_import_config_succeeds_with_no_env_vars(monkeypatch):
    monkeypatch.delenv("VAULT_ADDR", raising=False)
    monkeypatch.delenv("VAULT_TOKEN", raising=False)
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)

    importlib.reload(config)  # forces the module body to re-execute

    assert callable(config.get_toolcalling_llm_config)
    assert callable(config.get_database_url)


def test_get_database_url_calls_get_secret(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(config, "get_secret", lambda path, key: "postgresql+asyncpg://x")
    config.get_database_url.cache_clear()

    assert config.get_database_url() == "postgresql+asyncpg://x"


def test_get_database_url_uses_the_confirmed_real_vault_path(monkeypatch):
    """Regression guard: agentservice's own DB (checkpoints + evaluation_runs) now lives in a dedicated
    wave_admin_state database on the Yotta CPU node's Dockerized Postgres -- role agentservice_user, hostname
    `postgres`."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    captured = []

    def _fake_get_secret(path, key):
        captured.append((path, key))
        return "postgresql+asyncpg://x"

    monkeypatch.setattr(config, "get_secret", _fake_get_secret)
    config.get_database_url.cache_clear()

    config.get_database_url()

    assert captured == [("workmate/platform", "WAVE_ADMIN_DB_URL")]


def test_get_database_url_local_override_takes_precedence(monkeypatch):
    """Local-dev override, same convention as userservice's SYNCED_HR_DB_URL: the real Vault-sourced URL's
    hostname (`postgres`) is Docker-network-internal only, unreachable from a bare-metal dev machine."""
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://local-override")
    config.get_database_url.cache_clear()

    assert config.get_database_url() == "postgresql+asyncpg://local-override"
