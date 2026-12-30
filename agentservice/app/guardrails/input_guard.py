"""Runs BEFORE the Supervisor/Router (see orchestrator/graph.py) — sanitizes raw user input and blocks
prompt-injection/jailbreak attempts before they can influence intent classification at all."""
from typing import Optional

from app.guardrails import pii, prompt_injection


def check_input(message: str) -> tuple[bool, Optional[str]]:
    """Returns (is_safe, rejection_reason). rejection_reason is one of prompt_injection.classify_injection()'s
    category names, or "pii_in_input"."""
    injection_category = prompt_injection.classify_injection(message)
    if injection_category is not None:
        return False, injection_category
    if pii.contains_pii(message):
        return False, "pii_in_input"
    return True, None
