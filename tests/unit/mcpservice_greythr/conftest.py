"""Puts mcpservice/ on sys.path so this directory's tests can import the service's internal `app.*` modules the
same way they import each other at runtime."""
import os
import sys
from pathlib import Path

_MCPSERVICE_DIR = Path(__file__).resolve().parents[3] / "mcpservice"
if str(_MCPSERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(_MCPSERVICE_DIR))

