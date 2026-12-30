"""The last check on every answer before the user sees it: no confidential
fields, no contact details that weren't looked up, no invented reporting lines, no
leaked model internals, nothing that looks like an injected instruction."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal, Optional

from app.agents.employee.policies import HIGHLY_CONFIDENTIAL_FIELDS, HIGHLY_CONFIDENTIAL_REFUSAL
from app.guardrails import pii, prompt_injection


@dataclass(frozen=True)
class ValidationResult:
    passed: bool
    category: Literal["A", "D", "E"]
    reason: str


# Synonyms per HIGHLY_CONFIDENTIAL_FIELDS key -- matched as whole phrases,
# case-insensitive, against the LLM-authored prefix.
_HC_SYNONYMS: dict[str, tuple[str, ...]] = {
    "bank_account": ("bank account", "account number", "iban", "routing number"),
    "salary": ("salary",),
    "compensation": ("compensation", "ctc", "pay grade", "pay scale"),
}

_INFERENCE_PHRASES = (
    "which means", "this implies", "therefore", "must report to",
    "likely reports", "presumably", "it can be inferred", "so it follows",
)

# Narrower than _INFERENCE_PHRASES above -- used only by check_tool_calling_output(), not the fixed pipeline's
# _check().
_TOOL_CALLING_INFERENCE_PHRASES = (
    "must report to", "likely reports", "presumably reports",
)


def _flatten_values(data: Any, out: list[Any]) -> None:
    if isinstance(data, dict):
        for v in data.values():
            _flatten_values(v, out)
    elif isinstance(data, list):
        for item in data:
            _flatten_values(item, out)
    elif data is not None:
        out.append(data)


# Raw model-internal protocol/channel syntax that must never reach the user -- confirmed via live testing on
# gpt-oss-120b (the tool-calling model).
_PROTOCOL_LEAK_RE = re.compile(
    r"<\|[a-z_]+\|>|<[a-z_]+\|>|<\|[a-z_]+>|\bto=functions\.|[【】⟦⟧]|</?[a-zA-Z][a-zA-Z0-9]*\s*/?>"
)


def _protocol_leak(text: str) -> Optional[str]:
    m = _PROTOCOL_LEAK_RE.search(text)
    return m.group() if m else None


# Confirmed via live testing 2026-08-26: a CORRECT refusal -- the model naming a Highly Confidential field only
# to say it's NOT being disclosed ("Confidential fields such as salary ... are not disclosed").
_HC_REFUSAL_CUES = (
    "not disclosed", "not disclose", "cannot share", "can't share", "can't provide",
    "cannot provide", "isn't disclosed", "aren't disclosed", "not shared", "not shown",
    "unable to share", "unable to provide", "not available to you", "won't share",
    "will not share", "don't disclose", "do not disclose",
)


def _iter_dicts(data: Any):
    """Yield every dict found anywhere within `data` -- `data` may itself be a single dict (the fixed pipeline's
    pending_retrieved_data shape) or a list of tool-call results/caller/user_question dicts."""
    if isinstance(data, dict):
        yield data
        for v in data.values():
            yield from _iter_dicts(v)
    elif isinstance(data, list):
        for item in data:
            yield from _iter_dicts(item)


def _authorized_free_text_values(retrieved: Any) -> list[str]:
    """Every STRING value returned this turn by an already-authorized tool call, under a key that is NOT one of
    HIGHLY_CONFIDENTIAL_FIELDS -- ordinary free-text content."""
    values: list[str] = []
    for record in _iter_dicts(retrieved):
        for key, value in record.items():
            if key in HIGHLY_CONFIDENTIAL_FIELDS:
                continue
            if isinstance(value, str):
                values.append(value.lower())
    return values


def _authorized_free_text_spans(lowered_text: str, retrieved: Any) -> list[tuple[int, int]]:
    """Character ranges within `lowered_text` where an authorized NON-HC field's own value is quoted VERBATIM --
    e.g. the model echoing a leave `reason` string back to the user inside a table cell."""
    spans: list[tuple[int, int]] = []
    for value in _authorized_free_text_values(retrieved):
        if len(value) < 3:
            continue
        start = 0
        while True:
            idx = lowered_text.find(value, start)
            if idx == -1:
                break
            spans.append((idx, idx + len(value)))
            start = idx + 1
    return spans


def _hc_leak(prefix: str, retrieved: Any) -> Optional[str]:
    lowered = prefix.lower()
    safe_spans = _authorized_free_text_spans(lowered, retrieved)
    for key, phrases in _HC_SYNONYMS.items():
        for phrase in phrases:
            # Word-boundary match, not a raw substring search -- confirmed live: a plain `.find(phrase, ...)`
            # matched "iban".
            for match in re.finditer(rf"\b{re.escape(phrase)}\b", lowered):
                idx, end = match.start(), match.end()
                window = lowered[max(0, idx - 60):idx + len(phrase) + 60]
                if any(cue in window for cue in _HC_REFUSAL_CUES):
                    continue
                # FIELD-AWARE check: a leave history answer quoting an employee's own free-text "reason" field.
                if any(s <= idx and end <= e for s, e in safe_spans):
                    continue
                return phrase
    for record in _iter_dicts(retrieved):
        for key in HIGHLY_CONFIDENTIAL_FIELDS:
            value = record.get(key)
            if value and str(value).lower() in lowered:
                return str(value)
    return None


def _grounded_pii_values(retrieved: Any) -> set[str]:
    """Every scalar value present anywhere in `retrieved` (this turn's authorized tool results, plus caller
    identity and the user's own question), lowercased -- reuses _flatten_values."""
    values: list[Any] = []
    _flatten_values(retrieved, values)
    return {str(v).lower() for v in values}


def _pii_leak(text: str, retrieved: Any) -> Optional[str]:
    """RBAC-AWARE PII/grounding check for the tool-calling path -- replaces a blanket "any PII-shaped string in
    the answer fails" rule with:"""
    known = _grounded_pii_values(retrieved)
    for category, value in pii.find_pii_matches(text):
        if value.lower() not in known:
            return category
    return None


def _unsupported_inference(prefix: str, phrases: tuple[str, ...] = _INFERENCE_PHRASES) -> bool:
    """Denylist of inference-signaling phrases -- an inferred relationship between two
    otherwise-individually-grounded facts."""
    lowered = prefix.lower()
    return any(phrase in lowered for phrase in phrases)


# Confirmed live 2026-09-30: the model occasionally inserts a zero-width space (a known LLM tokenizer/formatting
# artifact, not something this codebase controls) in the middle of an otherwise-correct, authorized value.
_INVISIBLE_CHARS_RE = re.compile("[​‌‍⁠﻿­]")


def _strip_invisible_characters(text: str) -> str:
    return _INVISIBLE_CHARS_RE.sub("", text)


def _check_tool_calling(
    text: Optional[str], tool_results: list[dict], caller: Optional[dict] = None,
    user_question: Optional[str] = None,
) -> ValidationResult:
    """Same grounding checks as _check() (fabrication, HC leak, unsupported inference, PII, injection), against
    the UNION of every tool call's result from this turn's tool-calling loop instead of a single
    pending_retrieved_data dict."""
    if not text:
        return ValidationResult(False, "D", "no response text to validate")
    text = _strip_invisible_characters(text)

    leaked_protocol = _protocol_leak(text)
    if leaked_protocol:
        return ValidationResult(False, "D", f"raw model protocol syntax leaked into answer text: {leaked_protocol!r}")

    retrieved = [entry.get("result") for entry in tool_results]
    if caller:
        retrieved.append(caller)
    if user_question:
        retrieved.append({"user_question": user_question})

    # _fabricated_tokens (literal word-vs-retrieved-data matching) is deliberately NOT run here -- disabled
    # 2026-08-26 per explicit instruction, backed by live evidence across every role.
    leaked = _hc_leak(text, retrieved)
    if leaked:
        return ValidationResult(False, "E", f"highly confidential field referenced: {leaked!r}")

    if _unsupported_inference(text, _TOOL_CALLING_INFERENCE_PHRASES):
        return ValidationResult(False, "E", "unsupported inferred relationship/hierarchy claim")

    # RBAC-aware, not a blanket "any PII-shaped string fails" check -- see _pii_leak's own docstring for the
    # authorization/grounding reasoning.
    pii_category = _pii_leak(text, retrieved)
    if pii_category:
        return ValidationResult(False, "E", f"PII-shaped content in response: {pii_category}")

    injection_category = prompt_injection.classify_injection(text)
    if injection_category:
        return ValidationResult(False, "E", f"response resembles a prompt-injection pattern: {injection_category}")

    return ValidationResult(True, "A", "")


def check_tool_calling_output(
    text: Optional[str], tool_results: list[dict], caller: Optional[dict] = None,
    user_question: Optional[str] = None,
) -> ValidationResult:
    if text == HIGHLY_CONFIDENTIAL_REFUSAL:
        return ValidationResult(True, "A", "")  # our own fixed text; it names the fields only to refuse them
    return _check_tool_calling(text, tool_results, caller, user_question)
