"""Reverse-proxy routing table: maps public paths to the internal service that owns them."""
from typing import Optional

ROUTES = {
    "/auth": "USERSERVICE_URL",
    "/authorize": "USERSERVICE_URL",
    "/audit": "USERSERVICE_URL",
    "/demo": "USERSERVICE_URL",
    "/api/v1/ai": "AGENTSERVICE_URL",
    "/agents": "AGENTSERVICE_URL",
}


def resolve_route(path: str) -> Optional[str]:
    """Longest-prefix match against ROUTES -- returns the matched config.py env-var name (e.g."""
    best_prefix = None
    for prefix in ROUTES:
        if path == prefix or path.startswith(prefix + "/"):
            if best_prefix is None or len(prefix) > len(best_prefix):
                best_prefix = prefix
    return ROUTES[best_prefix] if best_prefix is not None else None
