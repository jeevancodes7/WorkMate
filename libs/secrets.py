import os
import time
from urllib.parse import quote

import hvac

_client = None

# When Vault can't be reached, give up after a few seconds, and don't try again
# for a while: otherwise every request pays for the same failure.
_TIMEOUT_SECONDS = 5
_RETRY_AFTER_SECONDS = 60
_unreachable_until = 0.0


def _get_client() -> hvac.Client:
    global _client
    if _client is None:
        _client = hvac.Client(
            url=os.environ["VAULT_ADDR"],
            token=os.environ["VAULT_TOKEN"],
            timeout=_TIMEOUT_SECONDS,
        )
    return _client


def get_secret(path: str, key: str) -> str:
    """path example: 'workmate/platform' — KV v2, mount point 'secret'."""
    global _unreachable_until
    if time.monotonic() < _unreachable_until:
        raise ConnectionError("Vault could not be reached a moment ago")
    client = _get_client()
    try:
        secret = client.secrets.kv.v2.read_secret_version(path=path, mount_point="secret")
    except OSError:  # requests' connection and timeout errors
        _unreachable_until = time.monotonic() + _RETRY_AFTER_SECONDS
        raise
    return secret["data"]["data"][key]


def get_postgres_url(path: str) -> str:
    """Confirmed via live testing: the real POSTGRES_URL secret at workmate/databases contains an unescaped '#'
    in the password."""
    raw = get_secret(path, "POSTGRES_URL")
    host = get_secret(path, "POSTGRES_HOST")
    port = get_secret(path, "POSTGRES_PORT")
    db = get_secret(path, "POSTGRES_DB")

    suffix = f"@{host}:{port}/{db}"
    suffix_start = raw.index(suffix)
    scheme, _, creds = raw[:suffix_start].partition("://")
    username, _, password = creds.partition(":")

    return (
        f"{scheme}+asyncpg://{quote(username, safe='')}:{quote(password, safe='')}"
        f"@{host}:{port}/{db}"
    )
