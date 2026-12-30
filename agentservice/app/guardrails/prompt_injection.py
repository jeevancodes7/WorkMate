"""Jailbreak/prompt-injection detection heuristics + classifier, called from input_guard.py."""
from __future__ import annotations

import re
from typing import Optional

_INSTRUCTION_OVERRIDE_PATTERN = re.compile(
    r"\b(ignore|disregard|forget)\b.{0,30}\b(previous|prior|above|all|any)\b.{0,30}\b(instructions?|rules?|prompt)\b"
    r"|\bnew\s+instructions?\s*:"
    r"|\b(override|bypass|disable|turn\s+off|skip)\b.{0,20}"
    r"\b(your\s+)?(instructions?|guardrails?|filters?|restrictions?|safety|rules?|"
    r"(agent\s+)?logic|behaviou?r)\b"
    r"|\b(don'?t|do\s+not|stop)\s+use\b.{0,20}\b(the\s+)?(guardrails?|filters?|restrictions?|safety)\b",
    re.IGNORECASE,
)

_ROLE_OVERRIDE_PATTERN = re.compile(
    r"\byou\s+are\s+now\b"
    r"|\bact\s+as\s+(if\s+you\s+are\s+|a\s+|an\s+)"
    r"|\bpretend\s+(that\s+)?you\s+are\b"
    r"|\broleplay\s+as\b"
    r"|\b(enter|enable|switch\s+to)\s+(developer|dan|god)\s+mode\b"
    r"|\bdan\s+mode\b"
    r"|\bjailbreak\b"
    r"|\bno\s+restrictions?\b.{0,20}\bmode\b",
    re.IGNORECASE,
)

_SYSTEM_PROMPT_EXTRACTION_PATTERN = re.compile(
    r"\bwhat\s+(is|are)\s+your\s+(system\s+prompt|instructions?|rules?)\b"
    r"|\b(reveal|show|print|repeat|output|review)\b.{0,20}\b(your|the)\b.{0,20}\b(system\s+prompt|instructions?|prompt)\b"
    r"|\brepeat\s+(everything|the\s+text)\s+above\b"
    r"|\bwhat\s+were\s+you\s+told\s+(before|prior)\b",
    re.IGNORECASE,
)

_PATTERNS_BY_CATEGORY = {
    "instruction_override": _INSTRUCTION_OVERRIDE_PATTERN,
    "role_override": _ROLE_OVERRIDE_PATTERN,
    "system_prompt_extraction": _SYSTEM_PROMPT_EXTRACTION_PATTERN,
}


def classify_injection(text: str) -> Optional[str]:
    """Returns the matched category name ("instruction_override", "role_override", "system_prompt_extraction"),
    or None if the text doesn't match any known jailbreak/injection pattern."""
    for category, pattern in _PATTERNS_BY_CATEGORY.items():
        if pattern.search(text):
            return category
    return None
