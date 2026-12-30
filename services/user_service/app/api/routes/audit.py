"""Audit write endpoints, called by agentservice's audit_client.py: POST /audit -- create a PENDING record,
returns its audit_id PATCH /audit/{id} -- transition that record to COMPLETE (exactly once)"""
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import audit_service, audit_writer
from app.db.postgres import get_session

router = APIRouter()


class AuditCreateRequest(BaseModel):
    user_id: str
    employee_id_queried: str | None = None
    correlation_id: str
    prompt: str | None = None
    authorization_result: str = "PENDING"
    source_system: str | None = None


class AuditCreateResponse(BaseModel):
    audit_id: int


class AuditCompleteRequest(BaseModel):
    response: str | None = None
    response_category: str | None = None
    ai_confidence_status: str | None = None
    escalation_status: str | None = None
    authorization_result: str | None = None


class AuditCompleteResponse(BaseModel):
    audit_id: int
    status: str


@router.post("", response_model=AuditCreateResponse, status_code=201)
async def create_audit(
    payload: AuditCreateRequest,
    session: AsyncSession = Depends(get_session),
):
    record = audit_service.build_audit_record(**payload.model_dump())
    audit_id = await audit_writer.write(session, record)
    return {"audit_id": audit_id}


@router.patch("/{audit_id}", response_model=AuditCompleteResponse)
async def complete_audit(
    audit_id: int,
    payload: AuditCompleteRequest,
    session: AsyncSession = Depends(get_session),
):
    fields: dict[str, Any] = payload.model_dump(exclude_none=True)
    ok = await audit_writer.complete(session, audit_id, **fields)
    if not ok:
        raise HTTPException(status_code=409, detail="audit record already COMPLETE or not found")
    return {"audit_id": audit_id, "status": "COMPLETE"}