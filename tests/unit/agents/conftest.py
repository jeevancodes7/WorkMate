"""Puts agentservice/ on sys.path so this directory's tests can import the service's internal `app.*` modules
the same way they import each other at runtime."""
import sys
from pathlib import Path

_AGENTSERVICE_DIR = Path(__file__).resolve().parents[3] / "agentservice"
if str(_AGENTSERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(_AGENTSERVICE_DIR))
