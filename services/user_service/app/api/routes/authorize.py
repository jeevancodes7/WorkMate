"""The one endpoint agentservice/mcpservice actually call per request: POST /authorize — verifies the JWT
(JWKS), checks row-level scope."""
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.api.dependencies import get_bearer_token
from security.keycloak_integration import authorization
from security.keycloak_integration.authorization import TokenValidationError

router = APIRouter()


class HierarchyContext(BaseModel):
    # Optional -- agentservice's lightweight lookup (agent.py's _fetch_hierarchy_context) may legitimately not
    # have these for a given target.
    target_department: str | None = None
    target_cost_centre: str | None = None
    manager_chain: list[str] = []


class AuthorizeRequest(BaseModel):
    target_employee_no: str | None = None
    hierarchy_context: HierarchyContext | None = None
    record: dict[str, Any] | None = None


class AuthorizeResponse(BaseModel):
    claims: dict[str, Any]
    allowed: bool
    allowed_fields: list[str] | None = None
    record: dict[str, Any] | None = None


@router.post("", response_model=AuthorizeResponse)
async def authorize(
    payload: AuthorizeRequest = AuthorizeRequest(),
    token: str = Depends(get_bearer_token),
):
    try:
        hierarchy_context = payload.hierarchy_context.model_dump() if payload.hierarchy_context else None
        return await authorization.authorize_and_filter(
            token, payload.target_employee_no, hierarchy_context, payload.record
        )
    except TokenValidationError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc