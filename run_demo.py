"""Starts the whole POC on this computer: python run_demo.py, then open
http://localhost:5173. Ctrl+C stops everything. Logs go to demo-logs/.

There is no login, so every port is meant for this computer only."""
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent
LOGS = ROOT / "demo-logs"
SHARED = {
    "PYTHONPATH": str(ROOT), "DEMO_MODE": "true", "MCP_SERVER_PORT": "8902",
    "USERSERVICE_URL": "http://127.0.0.1:8801", "AGENTSERVICE_URL": "http://127.0.0.1:8010",
    "MCPSERVER_URL": "http://127.0.0.1:8902/mcp", "CORS_ORIGINS": "http://localhost:5173",
    "VITE_API_BASE_URL": "http://127.0.0.1:8800",
    # Only has to match between the services started here.
    "MCP_SERVICE_SECRET": secrets.token_hex(32),
}


def _api(port: int) -> list[str]:
    return [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)]


SERVICES = {
    "services/user_service": _api(8801),
    "mcpservice": [sys.executable, "-m", "app.mcp_server"],
    "agentservice": _api(8010),  # not 8000, which is often taken
    "gatewayservice": _api(8800),
    "uiservice": ["node", "node_modules/vite/bin/vite.js", "--host", "localhost", "--port", "5173", "--strictPort"],
}


def main() -> None:
    LOGS.mkdir(exist_ok=True)
    running = {}
    try:
        for folder, command in SERVICES.items():
            settings = {k: v for k, v in dotenv_values(ROOT / folder / ".env").items() if v is not None}
            with open(LOGS / f"{Path(folder).name}.log", "w", encoding="utf-8") as log:
                running[folder] = subprocess.Popen(
                    command, cwd=ROOT / folder, env={**os.environ, **settings, **SHARED}, stdout=log, stderr=subprocess.STDOUT)
        print("Starting... open http://localhost:5173 in about 30 seconds. Ctrl+C stops it.", flush=True)
        while True:
            for folder, process in running.items():
                if process.poll() is not None:
                    sys.exit(f"{folder} stopped. See {LOGS / (Path(folder).name + '.log')}")
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        for process in running.values():
            process.terminate()


if __name__ == "__main__":
    main()
