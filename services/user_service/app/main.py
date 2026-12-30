"""services/user_service — Identity (Keycloak/SSO login, MFA, sessions) + authorization check."""
from fastapi import FastAPI
from app.api.routes import attendance_data, auth, authorize, audit, demo, health, leave_data
from app.observability.setup import init_observability

init_observability()

app = FastAPI(title="HRMS User Service")
app.include_router(auth.router, prefix="/auth")
app.include_router(authorize.router, prefix="/authorize")
app.include_router(audit.router, prefix="/audit")
app.include_router(leave_data.router, prefix="/tools")
app.include_router(attendance_data.router, prefix="/tools")
app.include_router(demo.router, prefix="/demo")
app.include_router(health.router)
