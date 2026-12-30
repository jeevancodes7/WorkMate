"""PII pattern detection, used by both input_guard (block PII-probing prompts) and output_guard (catch
accidental PII leakage) — not a replacement for userservice's field-level filtering, a second independent check."""
from __future__ import annotations

import re
from typing import Optional

_EMAIL_PATTERN = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")

# Indian mobile number: 10 digits starting 6-9, optional +91/0 prefix.
_PHONE_PATTERN = re.compile(r"\b(?:\+?91[-\s]?|0)?[6-9]\d{9}\b")

# PAN (Indian tax ID): 5 letters, 4 digits, 1 letter -- e.g. ABCDE1234F.
_PAN_PATTERN = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")

# Aadhaar-like: 12 digits, optionally grouped in 4s (e.g. "1234 5678 9012").
_AADHAAR_PATTERN = re.compile(r"\b\d{4}[-\s]?\d{4}[-\s]?\d{4}\b")

# Bank-account-/card-like: a long uninterrupted digit run (9-19 digits), optionally space/dash-grouped -- long
# enough that a real employee_no ("EMP1003", "WMUS0001") or a date/year never accidentally matches.
_BANK_ACCOUNT_PATTERN = re.compile(r"\b(?:\d[-\s]?){9,19}\d\b")

_PATTERNS_BY_CATEGORY = {
    "email": _EMAIL_PATTERN,
    "phone_number": _PHONE_PATTERN,
    "government_id": _PAN_PATTERN,
    "aadhaar_like": _AADHAAR_PATTERN,
    "bank_account_like": _BANK_ACCOUNT_PATTERN,
}


def contains_pii(text: str) -> Optional[str]:
    """Returns the matched category name, or None if no PII-shaped pattern
    is found. Checked in this fixed order; reports only the first match."""
    for category, pattern in _PATTERNS_BY_CATEGORY.items():
        if pattern.search(text):
            return category
    return None


def find_pii_matches(text: str) -> list[tuple[str, str]]:
    """Every PII-shaped match in `text`, as (category, matched_value) pairs -- unlike contains_pii."""
    matches: list[tuple[str, str]] = []
    for category, pattern in _PATTERNS_BY_CATEGORY.items():
        for m in pattern.finditer(text):
            matches.append((category, m.group()))
    return matches
