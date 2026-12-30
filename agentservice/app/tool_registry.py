"""Lightweight YAML-backed tool registry (tool_registry.yaml, same directory) -- domain membership,
enabled/disabled state, and a requires_auth flag for every domain agent's tools."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

import yaml

_REGISTRY_PATH = Path(__file__).parent / "tool_registry.yaml"
_cache: Optional[dict] = None


def _load() -> dict:
    global _cache
    if _cache is None:
        with open(_REGISTRY_PATH, "r", encoding="utf-8") as f:
            _cache = yaml.safe_load(f) or {}
    return _cache


def get_tools_for_domain(domain: str) -> dict[str, bool]:
    """Returns {tool_name: requires_auth} for every ENABLED tool registered under `domain` in
    tool_registry.yaml."""
    domain_tools = _load().get("tools", {}).get(domain, {})
    return {
        name: bool(cfg.get("requires_auth", True))
        for name, cfg in domain_tools.items()
        if cfg.get("enabled", False)
    }
