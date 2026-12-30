"""Attendance-data endpoints -- same conventions as leave_data.py (see that file's docstring): mock-greytHR
integration layer, no auth re-check here, {"category": ...} envelope on every response."""
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.postgres import get_session
from services.attendance_service import service as attendance_service

router = APIRouter()


@router.get("/attendance/daily/{employee_no}")
async def get_daily_attendance(employee_no: str, date: str, session: AsyncSession = Depends(get_session)):
    return await attendance_service.get_daily(session, employee_no, date)


@router.get("/attendance/monthly/{employee_no}")
async def get_monthly_attendance(employee_no: str, month: str, session: AsyncSession = Depends(get_session)):
    return await attendance_service.get_monthly_summary(session, employee_no, month)


@router.get("/attendance/status/{employee_no}")
async def get_attendance_status(employee_no: str, date: str, session: AsyncSession = Depends(get_session)):
    return await attendance_service.get_status(session, employee_no, date)


@router.get("/attendance/swipe/{employee_no}")
async def get_swipe_details(employee_no: str, date: str, session: AsyncSession = Depends(get_session)):
    return await attendance_service.get_swipe_details(session, employee_no, date)


@router.get("/attendance/history/{employee_no}")
async def get_attendance_history(
    employee_no: str, start_date: str, end_date: str, session: AsyncSession = Depends(get_session),
):
    return await attendance_service.get_history(session, employee_no, start_date, end_date)


@router.get("/attendance/working-hours/{employee_no}")
async def get_working_hours(
    employee_no: str, start_date: str, end_date: str, session: AsyncSession = Depends(get_session),
):
    return await attendance_service.get_working_hours(session, employee_no, start_date, end_date)


@router.get("/attendance/exceptions/{employee_no}")
async def get_attendance_exceptions(
    employee_no: str, start_date: str, end_date: str, session: AsyncSession = Depends(get_session),
):
    return await attendance_service.get_exceptions(session, employee_no, start_date, end_date)


@router.get("/attendance/shift/{employee_no}")
async def get_shift_details(employee_no: str, date: str, session: AsyncSession = Depends(get_session)):
    return await attendance_service.get_shift_details(session, employee_no, date)


class TeamDailyRequest(BaseModel):
    employee_nos: list[str]
    date: str


@router.post("/attendance/team-daily")
async def get_team_attendance(payload: TeamDailyRequest, session: AsyncSession = Depends(get_session)):
    return await attendance_service.get_team_daily(session, payload.employee_nos, payload.date)


class PendingTeamRegularizationRequest(BaseModel):
    employee_nos: Optional[list[str]] = None  # None = org-wide (HR/executive)


@router.post("/attendance/team-pending")
async def get_pending_team_regularization_requests(payload: PendingTeamRegularizationRequest, session: AsyncSession = Depends(get_session)):
    return await attendance_service.get_pending_team_regularizations(session, payload.employee_nos)


@router.get("/attendance/regularization/{request_id}")
async def get_regularization_request(request_id: int, session: AsyncSession = Depends(get_session)):
    return await attendance_service.get_regularization_by_id(session, request_id)


class ValidateRegularizationRequest(BaseModel):
    employee_no: str
    date: str
    check_in: str
    check_out: str
    reason: str


@router.post("/attendance/regularization/validate")
async def validate_regularization_request(payload: ValidateRegularizationRequest, session: AsyncSession = Depends(get_session)):
    return await attendance_service.validate_regularization(
        session, employee_no=payload.employee_no, attendance_date=payload.date,
        check_in=payload.check_in, check_out=payload.check_out, reason=payload.reason,
    )


class SubmitRegularizationRequest(BaseModel):
    employee_no: str
    date: str
    check_in: str
    check_out: str
    reason: str
    confirmation_token: str


@router.post("/attendance/regularization/submit")
async def submit_regularization_request(payload: SubmitRegularizationRequest, session: AsyncSession = Depends(get_session)):
    return await attendance_service.submit_regularization(
        session, employee_no=payload.employee_no, attendance_date=payload.date,
        check_in=payload.check_in, check_out=payload.check_out, reason=payload.reason,
        confirmation_token=payload.confirmation_token,
    )


class RequestActionPayload(BaseModel):
    employee_no: str
    request_id: int


@router.post("/attendance/regularization/withdraw")
async def withdraw_regularization_request(payload: RequestActionPayload, session: AsyncSession = Depends(get_session)):
    return await attendance_service.withdraw_regularization(
        session, employee_no=payload.employee_no, request_id=payload.request_id,
    )


class ApprovalActionPayload(BaseModel):
    approver_employee_no: str
    request_id: int


@router.post("/attendance/regularization/approve")
async def approve_regularization_request(payload: ApprovalActionPayload, session: AsyncSession = Depends(get_session)):
    return await attendance_service.approve_regularization(
        session, approver_employee_no=payload.approver_employee_no, request_id=payload.request_id,
    )


@router.post("/attendance/regularization/reject")
async def reject_regularization_request(payload: ApprovalActionPayload, session: AsyncSession = Depends(get_session)):
    return await attendance_service.reject_regularization(
        session, approver_employee_no=payload.approver_employee_no, request_id=payload.request_id,
    )
