"""Puts services/user_service/ on sys.path so this directory's tests can import the service's internal `app.*`
modules the same way they import each other at runtime."""
import sys
from pathlib import Path

_USER_SERVICE_DIR = Path(__file__).resolve().parents[3] / "services" / "user_service"
if str(_USER_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(_USER_SERVICE_DIR))
