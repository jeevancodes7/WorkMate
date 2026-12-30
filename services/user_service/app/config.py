"""userservice configuration — Keycloak issuer/JWKS URI, DB connection, from env."""
import os
from functools import lru_cache

from libs.secrets import get_postgres_url

KEYCLOAK_ISSUER = os.getenv("KEYCLOAK_ISSUER")
KEYCLOAK_JWKS_URI = os.getenv("KEYCLOAK_JWKS_URI")
JWKS_CACHE_TTL_SECONDS = int(os.getenv("JWKS_CACHE_TTL_SECONDS", "300"))


@lru_cache(maxsize=1)
def get_database_url() -> str:
    """Fetched from Vault lazily, on first call — not at import time, so `import app.config` never requires
    VAULT_ADDR/VAULT_TOKEN unless/until the DB connection is actually needed."""
    local_override = os.getenv("DATABASE_URL")
    if local_override:
        return local_override
    return get_postgres_url("workmate/databases")
