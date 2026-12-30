"""Shared structured-logging setup. Written once here; every service's own `app/observability/setup.py` just
calls `setup_logging(service_name)` instead of re-implementing formatter/handler config four times."""
import logging
import sys

from pythonjsonlogger import jsonlogger

from libs.observability.correlation import CorrelationIdFilter


def setup_logging(service_name: str, level: str = "info") -> logging.Logger:
    """Configure a JSON-structured logger tagged with `service_name`, so log aggregation (Loki) can filter/group
    consistently across all services."""
    logger = logging.getLogger(service_name)
    logger.setLevel(level.upper())
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(CorrelationIdFilter())
    formatter = jsonlogger.JsonFormatter(
        "%(asctime)s %(name)s %(levelname)s %(correlation_id)s %(message)s",
        rename_fields={"asctime": "ts", "name": "service", "levelname": "level", "message": "msg"},
    )
    handler.setFormatter(formatter)
    logger.addHandler(handler)
    return logger
