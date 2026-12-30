"""Gateway configuration — upstream service URLs and rate-limit settings, from env."""
import os

# Defaults are Docker-compose-internal hostnames -- fine inside compose, but confirmed via live testing (the
# same trap agentservice's USERSERVICE_URL hit earlier) that these don't resolve bare-metal.
USERSERVICE_URL = os.getenv("USERSERVICE_URL", "http://userservice:8000")
MCPSERVICE_URL = os.getenv("MCPSERVICE_URL", "http://mcpservice:8000")
AGENTSERVICE_URL = os.getenv("AGENTSERVICE_URL", "http://agentservice:8000")
RATE_LIMIT_PER_MINUTE = int(os.getenv("RATE_LIMIT_PER_MINUTE", "120"))

# The gateway is now the browser-facing origin (uiservice points here, not
# at agentservice directly) -- same CORS need/fix as agentservice hit first.
CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",") if o.strip()]
