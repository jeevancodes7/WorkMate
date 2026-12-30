"""Agentservice — the Supervisor/Router (LangGraph) plus the three in-scope agents (Employee Information,
Attendance, Leave), guardrails, LLM provider, conversation memory, and evaluation harness."""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from langgraph.checkpoint.memory import MemorySaver
from app.agents.attendance import graph as attendance_graph
from app.agents.employee import graph as employee_graph
from app.agents.leave import graph as leave_graph
from app.agents.shared import mcp_client
from app.api.routes import chat, agents, health
from app.config import CORS_ORIGINS
from app.memory.state_store import close_checkpointer, get_checkpointer
from app.observability.setup import init_observability
from app.orchestrator.graph import build_graph

# NOTE on Windows: psycopg's async mode (used by the LangGraph checkpointer) can't run on Windows' default
# ProactorEventLoop -- confirmed via live testing.

init_observability()
logger = logging.getLogger("agentservice.main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # The real Postgres-backed checkpointer is preferred -- multi-turn state actually survives a restart with
    # it.
    try:
        checkpointer = await get_checkpointer()
    except Exception:
        logger.warning(
            "Postgres checkpointer unavailable -- falling back to in-memory "
            "MemorySaver. Conversation state will NOT survive a restart "
            "until the real Postgres host is reachable again.",
            exc_info=True,
        )
        checkpointer = MemorySaver()
    app.state.compiled_graph = build_graph(checkpointer=checkpointer)
    yield
    await close_checkpointer()
    # Close the shared connections so none are leaked on shutdown.
    await mcp_client.close_client()
    await employee_graph.AGENT.close_http_client()
    await leave_graph.AGENT.close_http_client()
    await attendance_graph.AGENT.close_http_client()


app = FastAPI(title="HRMS Agent Service", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(chat.router, prefix="/api/v1/ai")
app.include_router(agents.router, prefix="/agents")
app.include_router(health.router)
