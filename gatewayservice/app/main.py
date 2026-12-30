"""Single entry point for the platform (SAD Layer 2 — API Gateway). Every client request lands here first, never
directly on userservice/mcpservice/agentservice."""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.api.routes import health
from app.config import CORS_ORIGINS
from app.observability.setup import init_observability
from app.proxy import router as proxy_router

init_observability()

app = FastAPI(title="HRMS AI Platform Gateway")
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
# health mounted BEFORE proxy's catch-all -- route registration order
# decides precedence, and proxy.py's "/{full_path:path}" would otherwise
# shadow "/health" (and anything else) if included first.
app.include_router(health.router)
app.include_router(proxy_router)
