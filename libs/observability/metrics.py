"""Shared Prometheus metrics setup."""
from prometheus_client import Counter, Histogram

REQUEST_COUNT = Counter(
    "hrms_request_total", "Total requests received", ["service", "route", "status"]
)
REQUEST_LATENCY = Histogram(
    "hrms_request_latency_seconds", "Request latency in seconds", ["service", "route"]
)


def setup_metrics(service_name: str) -> None:
    """No-op hook reserved for service-specific metric registration at startup."""
    return None
