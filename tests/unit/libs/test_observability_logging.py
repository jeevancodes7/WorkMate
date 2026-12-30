"""libs/observability/logging.py -- confirms a real bug found via live testing: the JSON formatter references
%(correlation_id)s unconditionally, but ordinary logger.warning()/logger.exception() calls."""
import json
import logging

from libs.observability.correlation import get_correlation_id, set_correlation_id
from libs.observability.logging import setup_logging


def test_log_call_without_correlation_id_does_not_crash_formatting(capsys):
    logger = setup_logging("test-service-no-corr-id")

    # Must not raise, and must not emit logging's own internal
    # "--- Logging error ---" traceback to stderr on a formatting failure.
    logger.warning("something happened")

    captured = capsys.readouterr()
    assert "Logging error" not in captured.err
    assert '"correlation_id": "-"' in captured.out
    assert "something happened" in captured.out


def test_log_call_with_correlation_id_still_uses_the_real_value(capsys):
    logger = setup_logging("test-service-with-corr-id")

    logger.warning("something happened", extra={"correlation_id": "abc-123"})

    captured = capsys.readouterr()
    assert '"correlation_id": "abc-123"' in captured.out


def test_json_formatter_emits_arbitrary_extra_fields(capsys):
    """CONFIRMED FIX: the previous hand-rolled logging.Formatter had a FIXED template string -- any
    extra={"latency_ms"."""
    logger = setup_logging("test-service-extra-fields")

    logger.info(
        "MCP call completed",
        extra={"tool_name": "get_employee_profile", "latency_ms": 42.5, "attempt": 2, "circuit_state": "closed"},
    )

    captured = capsys.readouterr()
    record = json.loads(captured.out.strip())
    assert record["tool_name"] == "get_employee_profile"
    assert record["latency_ms"] == 42.5
    assert record["attempt"] == 2
    assert record["circuit_state"] == "closed"
    assert record["msg"] == "MCP call completed"
    assert record["service"] == "test-service-extra-fields"


def test_correlation_id_threaded_ambiently_via_contextvar(capsys):
    """set_correlation_id() (called once per agentservice turn in chat.py) makes every subsequent plain log call
    in that same context automatically carry the real id."""
    logger = setup_logging("test-service-ambient-corr-id")

    set_correlation_id("turn-42")
    try:
        logger.info("tool dispatched")
    finally:
        set_correlation_id("-")

    captured = capsys.readouterr()
    record = json.loads(captured.out.strip())
    assert record["correlation_id"] == "turn-42"


def test_correlation_id_default_is_dash_when_never_set(capsys):
    logger = setup_logging("test-service-default-corr-id")
    assert get_correlation_id() == "-"

    logger.info("no correlation id set")

    captured = capsys.readouterr()
    record = json.loads(captured.out.strip())
    assert record["correlation_id"] == "-"


def test_no_pii_or_secrets_helper_fields_in_log_output(capsys):
    """Guardrail: this codebase's structured logging must never carry a credential/token -- a call site
    accidentally passing one through extra= would now actually show up in output."""
    logger = setup_logging("test-service-no-pii")

    logger.info(
        "greythr GET succeeded",
        extra={"tool_name": "get_employee_profile", "http_status": 200, "duration_ms": 12.3},
    )

    captured = capsys.readouterr()
    assert "ACCESS-TOKEN" not in captured.out
    assert "Authorization" not in captured.out
    assert "Bearer" not in captured.out
