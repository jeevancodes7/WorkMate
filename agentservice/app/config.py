"""agentservice configuration — LLM provider endpoint, downstream service URLs,
own DB connection (LangGraph checkpoints + evaluation run history)."""
import os
from functools import lru_cache
from typing import Optional

from libs.secrets import get_secret

MCPSERVICE_URL = os.getenv("MCPSERVICE_URL")
USERSERVICE_URL = os.getenv("USERSERVICE_URL")

CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",") if o.strip()]

# MCP migration: mcpservice's real MCP server (app/mcp_server.py there), replacing MCPSERVICE_URL's REST
# endpoints one tool at a time.
MCPSERVER_URL = os.getenv("MCPSERVER_URL")

# Confirmed live 2026-09-11: fastmcp's Client(MCPSERVER_URL) previously had NO timeout at all (neither at
# construction nor per-call), so a single MCP tool call with a slow/looping downstream chain.
MCP_TOOL_CALL_TIMEOUT_SECONDS = float(os.getenv("MCP_TOOL_CALL_TIMEOUT_SECONDS", "60.0"))

# Hard ceiling on TOTAL time spent across every LLM call in one domain agent's turn
# (agents/{employee,leave,attendance}/graph.py's THINK node may run up to MAX_TOOL_CALL_ITERATIONS times).
LLM_TURN_BUDGET_SECONDS = float(os.getenv("LLM_TURN_BUDGET_SECONDS", "90.0"))

# Per-domain ceiling for the multi-domain orchestrator's fan-out (orchestrator/ graph.py's
# multi_domain_dispatch_node) -- bounds each individual run_*_agent_graph() call.
MULTI_DOMAIN_DISPATCH_TIMEOUT_SECONDS = float(os.getenv("MULTI_DOMAIN_DISPATCH_TIMEOUT_SECONDS", "100.0"))

# Bounds orchestrator/identity_resolution.py's resolve_employee_name() -- one bulk-roster + per-row-authorize
# round trip.
IDENTITY_RESOLUTION_TIMEOUT_SECONDS = float(os.getenv("IDENTITY_RESOLUTION_TIMEOUT_SECONDS", "15.0"))

# Bounds fastmcp.Client's initial connect/handshake phase specifically -- separate from
# MCP_TOOL_CALL_TIMEOUT_SECONDS above, which bounds each already-connected tool call.
MCP_INIT_TIMEOUT_SECONDS = float(os.getenv("MCP_INIT_TIMEOUT_SECONDS", "10.0"))

# Bounds how many MCP tool calls ONE domain agent's process can have in flight at once, across every concurrent
# user turn AND all internal fan-out.
MCP_CALL_CONCURRENCY_LIMIT = int(os.getenv("MCP_CALL_CONCURRENCY_LIMIT", "15"))


@lru_cache(maxsize=1)
def get_database_url() -> str:
    """Fetched from Vault lazily, on first call -- not at import time, same laziness convention as
    get_llm_config()/userservice's own get_synced_hr_db_url()."""
    local_override = os.getenv("DATABASE_URL")
    if local_override:
        return local_override
    return get_secret("workmate/platform", "WAVE_ADMIN_DB_URL")


@lru_cache(maxsize=16)
def get_toolcalling_llm_config(model_override: Optional[str] = None) -> dict:
    """Originally added separate from get_llm_config() specifically because cerebro-llm's backend had no
    --tool-call-parser configured."""
    # LLM_PROVIDER picks the service: bedrock, groq, or (unset) whatever is set up.
    provider = os.getenv("LLM_PROVIDER", "").lower()
    if provider == "groq":
        return {
            "provider": "groq",
            "base_url": "https://api.groq.com/openai/v1",
            "api_key": os.environ["GROQ_API_KEY"],
            "model": model_override or os.getenv("GROQ_MODEL_ID") or "openai/gpt-oss-120b",
            "routing_model": "openai/gpt-oss-20b",  # sorting a question by topic is simple; it has its own limit
            # Used in turn when a model reaches its own rate limit.
            "fallbacks": ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"],
            # Groq's free limit is 8,000 tokens a minute, so one long list would fail the whole question.
            "max_result_chars": 10_000,
        }
    bedrock_key = os.getenv("AWS_BEARER_TOKEN_BEDROCK")
    if bedrock_key:  # Amazon Bedrock, set up entirely in .env: no Vault needed.
        model = model_override or os.getenv("BEDROCK_MODEL_ID")
        if not model:
            raise RuntimeError("BEDROCK_MODEL_ID is not set in agentservice/.env")
        return {
            "provider": "bedrock",
            "base_url": f"https://bedrock-runtime.{os.environ['AWS_REGION']}.amazonaws.com",
            "api_key": bedrock_key,
            "model": model,
        }
    env_override = os.getenv("TOOLCALL_MODEL_OVERRIDE")
    return {
        "base_url": get_secret("workmate/llm", "CEREBRO_BASE_URL"),
        "api_key": get_secret("workmate/llm", "CEREBRO_API_KEY"),
        "model": model_override or env_override or get_secret("workmate/llm", "CEREBRO_MODEL"),
    }
