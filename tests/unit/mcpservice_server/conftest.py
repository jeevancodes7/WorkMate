"""Puts mcpservice/ on sys.path so this directory's tests can import the service's internal `app.*` modules --
same convention as tests/unit/mcpservice_greythr/conftest.py."""
import os
import sys
from pathlib import Path

_MCPSERVICE_DIR = Path(__file__).resolve().parents[3] / "mcpservice"
if str(_MCPSERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(_MCPSERVICE_DIR))

os.environ.setdefault("USERSERVICE_URL", "http://testserver")
os.environ.setdefault("MCP_SERVICE_SECRET", "test-mcp-service-shared-secret-value")
