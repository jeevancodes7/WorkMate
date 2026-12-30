"""Puts gatewayservice/ on sys.path so this directory's tests can import the service's internal `app.*` modules
the same way they import each other at runtime."""
import sys
from pathlib import Path

_GATEWAYSERVICE_DIR = Path(__file__).resolve().parents[3] / "gatewayservice"
if str(_GATEWAYSERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(_GATEWAYSERVICE_DIR))
