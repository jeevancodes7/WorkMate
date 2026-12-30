"""Thin per-service call into the shared observability setup in libs/observability."""
from libs.observability.logging import setup_logging
from libs.observability.metrics import setup_metrics
from libs.observability.tracing import setup_tracing

SERVICE_NAME = "gatewayservice"


def init_observability():
    setup_logging(SERVICE_NAME)
    setup_metrics(SERVICE_NAME)
    setup_tracing(SERVICE_NAME)
