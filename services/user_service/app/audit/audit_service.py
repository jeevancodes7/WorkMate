"""Builds the audit record shape and hands it to audit_writer for
PENDING-then-COMPLETE persistence (see audit_writer.py for the immutability
model)."""
from typing import Any


def build_audit_record(
    *,
    user_id: str,
    employee_id_queried: str | None,
    correlation_id: str,
    prompt: str | None,
    authorization_result: str,
    source_system: str | None = None,
    response: str | None = None,
    response_category: str | None = None,
    ai_confidence_status: str | None = None,
    escalation_status: str | None = None,
) -> dict[str, Any]:
    return {
        "user_id": user_id,
        "employee_id_queried": employee_id_queried,
        "correlation_id": correlation_id,
        "prompt": prompt,
        "authorization_result": authorization_result,
        "source_system": source_system,
        "response": response,
        "response_category": response_category,
        "ai_confidence_status": ai_confidence_status,
        "escalation_status": escalation_status,
    }