"""Leave-data endpoints -- the mock-greytHR integration layer's HTTP surface, mirroring employee_data.py's
shape/conventions exactly (see that file's own docstring)."""
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.postgres import get_session
from services.leave_service import service as leave_service

router = APIRouter()


@router.get("/leave/balance/{employee_no}")
async def get_leave_balance(employee_no: str, year: int, session: AsyncSession = Depends(get_session)):
    return await leave_service.get_balances(session, employee_no, year)


@router.get("/leave/history/{employee_no}")
async def get_leave_history(employee_no: str, session: AsyncSession = Depends(get_session)):
    return await leave_service.get_history(session, employee_no)


@router.get("/leave/request/{request_id}")
async def get_leave_request(request_id: int, session: AsyncSession = Depends(get_session)):
    return await leave_service.get_request_by_id(session, request_id)


@router.get("/leave/types")
async def get_leave_types(session: AsyncSession = Depends(get_session)):
    return await leave_service.get_leave_types(session)


@router.get("/leave/calendar/{employee_no}")
async def get_leave_calendar(
    employee_no: str, start_date: str, end_date: str, session: AsyncSession = Depends(get_session),
):
    return await leave_service.get_own_calendar(session, employee_no, start_date, end_date)


@router.get("/leave/holidays")
async def get_holiday_calendar(
    start_date: str, end_date: str, location: Optional[str] = None, session: AsyncSession = Depends(get_session),
):
    return await leave_service.get_holidays(session, start_date, end_date, location)


class TeamCalendarRequest(BaseModel):
    employee_nos: list[str]


@router.post("/leave/team-calendar")
async def get_team_leave_calendar(payload: TeamCalendarRequest, session: AsyncSession = Depends(get_session)):
    return await leave_service.get_team_calendar(session, payload.employee_nos)


class PendingTeamRequest(BaseModel):
    employee_nos: Optional[list[str]] = None  # None = org-wide (HR/executive), matching leave_service's own contract


@router.post("/leave/team-pending")
async def get_pending_team_leave_requests(payload: PendingTeamRequest, session: AsyncSession = Depends(get_session)):
    return await leave_service.get_pending_team_requests(session, payload.employee_nos)


class ValidateLeaveRequest(BaseModel):
    employee_no: str
    leave_type: str
    start_date: str
    end_date: str
    session_type: str = "full_day"


@router.post("/leave/validate")
async def validate_leave_request(payload: ValidateLeaveRequest, session: AsyncSession = Depends(get_session)):
    return await leave_service.validate_request(
        session, employee_no=payload.employee_no, leave_type=payload.leave_type,
        start_date=payload.start_date, end_date=payload.end_date, session_type=payload.session_type,
    )


class SubmitLeaveRequest(BaseModel):
    employee_no: str
    leave_type: str
    start_date: str
    end_date: str
    session_type: str = "full_day"
    reason: Optional[str] = None
    confirmation_token: str


@router.post("/leave/submit")
async def submit_leave_request(payload: SubmitLeaveRequest, session: AsyncSession = Depends(get_session)):
    return await leave_service.submit_request(
        session, employee_no=payload.employee_no, leave_type=payload.leave_type,
        start_date=payload.start_date, end_date=payload.end_date, session_type=payload.session_type,
        reason=payload.reason, confirmation_token=payload.confirmation_token,
    )


class RequestActionPayload(BaseModel):
    employee_no: str
    request_id: int


@router.post("/leave/withdraw")
async def withdraw_leave_request(payload: RequestActionPayload, session: AsyncSession = Depends(get_session)):
    return await leave_service.withdraw_request(session, employee_no=payload.employee_no, request_id=payload.request_id)


@router.post("/leave/cancel")
async def cancel_leave_request(payload: RequestActionPayload, session: AsyncSession = Depends(get_session)):
    return await leave_service.cancel_request(session, employee_no=payload.employee_no, request_id=payload.request_id)


class ApprovalActionPayload(BaseModel):
    approver_employee_no: str
    request_id: int


@router.post("/leave/approve")
async def approve_leave_request(payload: ApprovalActionPayload, session: AsyncSession = Depends(get_session)):
    return await leave_service.approve_request(
        session, approver_employee_no=payload.approver_employee_no, request_id=payload.request_id,
    )


@router.post("/leave/reject")
async def reject_leave_request(payload: ApprovalActionPayload, session: AsyncSession = Depends(get_session)):
    return await leave_service.reject_request(
        session, approver_employee_no=payload.approver_employee_no, request_id=payload.request_id,
    )
