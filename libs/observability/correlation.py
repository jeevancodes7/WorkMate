"""Request/turn-scoped correlation ID, threaded ambiently via contextvars -- same convention mcpservice's
greythr/employee_query.py already established for its own `_PROFILE_SPANS` diagnostic contextvar."""
import logging
from contextvars import ContextVar

_CORRELATION_ID: ContextVar[str] = ContextVar("_CORRELATION_ID", default="-")


def get_correlation_id() -> str:
    return _CORRELATION_ID.get()


def set_correlation_id(value: str) -> None:
    _CORRELATION_ID.set(value)


class CorrelationIdFilter(logging.Filter):
    """Stamps the current turn's correlation id onto every record that doesn't already carry one explicitly via
    `extra={"correlation_id": ...}` (audit-record call sites keep doing that themselves, unaffected)."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not getattr(record, "correlation_id", None):
            record.correlation_id = get_correlation_id()
        return True
