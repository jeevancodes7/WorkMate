"""services/attendance_service/service.py -- regularization validate/submit
confirmation-token contract and business-rule checks, mirroring
test_leave_service.py's conventions and import shape."""
from unittest.mock import AsyncMock

import pytest

from services.attendance_service import repository as attendance_repository
from services.attendance_service import service as attendance_service


@pytest.mark.asyncio
async def test_get_status_returns_only_the_status_field(monkeypatch):
    monkeypatch.setattr(attendance_repository, "get_daily", AsyncMock(return_value={
        "employee_no": "WMI901", "attendance_date": "2026-08-30", "status": "present",
        "check_in": "09:00:00", "check_out": "18:00:00", "working_hours": 9.0,
    }))

    result = await attendance_service.get_status(AsyncMock(), "WMI901", "2026-08-30")

    assert result == {"category": "SUCCESS", "date": "2026-08-30", "status": "present"}


@pytest.mark.asyncio
async def test_get_status_not_found(monkeypatch):
    monkeypatch.setattr(attendance_repository, "get_daily", AsyncMock(return_value=None))

    result = await attendance_service.get_status(AsyncMock(), "WMI901", "2026-08-30")

    assert result["category"] == "NOT_FOUND"


@pytest.mark.asyncio
async def test_get_swipe_details_returns_only_punch_times(monkeypatch):
    monkeypatch.setattr(attendance_repository, "get_daily", AsyncMock(return_value={
        "employee_no": "WMI901", "attendance_date": "2026-08-30", "status": "present",
        "check_in": "09:00:00", "check_out": "18:00:00", "working_hours": 9.0,
    }))

    result = await attendance_service.get_swipe_details(AsyncMock(), "WMI901", "2026-08-30")

    assert result == {"category": "SUCCESS", "date": "2026-08-30", "check_in": "09:00:00", "check_out": "18:00:00"}


@pytest.mark.asyncio
async def test_get_working_hours_sums_the_range(monkeypatch):
    monkeypatch.setattr(attendance_repository, "get_range", AsyncMock(return_value=[
        {"employee_no": "WMI901", "attendance_date": "2026-08-28", "status": "present", "check_in": "09:00", "check_out": "18:00", "working_hours": 9.0},
        {"employee_no": "WMI901", "attendance_date": "2026-08-29", "status": "present", "check_in": "09:00", "check_out": "17:00", "working_hours": 8.0},
        {"employee_no": "WMI901", "attendance_date": "2026-08-30", "status": "absent", "check_in": None, "check_out": None, "working_hours": None},
    ]))

    result = await attendance_service.get_working_hours(AsyncMock(), "WMI901", "2026-08-28", "2026-08-30")

    assert result["category"] == "SUCCESS"
    assert len(result["daily"]) == 2
    assert result["total_working_hours"] == 17.0


@pytest.mark.asyncio
async def test_get_exceptions_flags_absent_and_missing_punches(monkeypatch):
    monkeypatch.setattr(attendance_repository, "get_range", AsyncMock(return_value=[
        {"employee_no": "WMI901", "attendance_date": "2026-08-28", "status": "present", "check_in": "09:00", "check_out": "18:00", "working_hours": 9.0},
        {"employee_no": "WMI901", "attendance_date": "2026-08-29", "status": "absent", "check_in": None, "check_out": None, "working_hours": None},
        {"employee_no": "WMI901", "attendance_date": "2026-08-30", "status": "present", "check_in": "09:00", "check_out": None, "working_hours": None},
    ]))

    result = await attendance_service.get_exceptions(AsyncMock(), "WMI901", "2026-08-28", "2026-08-30")

    assert result["category"] == "SUCCESS"
    dates = {e["attendance_date"]: e["exception_types"] for e in result["exceptions"]}
    assert dates["2026-08-29"] == ["absent"]
    assert "missing_check_out" in dates["2026-08-30"]
    assert "2026-08-28" not in dates  # a clean record isn't flagged


@pytest.mark.asyncio
async def test_get_exceptions_flags_minimum_hours(monkeypatch):
    monkeypatch.setattr(attendance_repository, "get_range", AsyncMock(return_value=[
        {"employee_no": "WMI901", "attendance_date": "2026-08-28", "status": "present", "check_in": "09:00", "check_out": "11:00", "working_hours": 2.0},
    ]))

    result = await attendance_service.get_exceptions(AsyncMock(), "WMI901", "2026-08-28", "2026-08-28")

    assert result["exceptions"][0]["exception_types"] == ["minimum_hours_exception"]


@pytest.mark.asyncio
async def test_get_shift_details_returns_authoritative_default(monkeypatch):
    result = await attendance_service.get_shift_details(AsyncMock(), "WMI901", "2026-08-30")

    assert result["category"] == "SUCCESS"
    assert result["shift"]["shift_name"] == "General Shift"


@pytest.mark.asyncio
async def test_validate_regularization_response_matches_spec_structured_shape(monkeypatch):
    monkeypatch.setattr(attendance_repository, "has_pending_regularization", AsyncMock(return_value=False))

    result = await attendance_service.validate_regularization(
        AsyncMock(), employee_no="WMI901", attendance_date="2026-08-19",
        check_in="09:00", check_out="18:00", reason="forgot to punch out",
    )

    for key in ("valid", "validation_errors", "warnings", "required_missing_fields", "eligible", "action_summary"):
        assert key in result
    assert result["eligible"] is True


@pytest.mark.asyncio
async def test_validate_regularization_computes_a_stable_token(monkeypatch):
    monkeypatch.setattr(attendance_repository, "has_pending_regularization", AsyncMock(return_value=False))

    result = await attendance_service.validate_regularization(
        AsyncMock(), employee_no="WMI901", attendance_date="2026-08-19",
        check_in="09:00", check_out="18:00", reason="forgot to punch out",
    )

    assert result["category"] == "SUCCESS"
    assert result["valid"] is True
    assert len(result["confirmation_token"]) == 16


@pytest.mark.asyncio
async def test_validate_rejects_future_date():
    result = await attendance_service.validate_regularization(
        AsyncMock(), employee_no="WMI901", attendance_date="2099-01-01",
        check_in="09:00", check_out="18:00", reason="future",
    )

    assert result["category"] == "VALIDATION_ERROR"
    assert result["valid"] is False


@pytest.mark.asyncio
async def test_validate_rejects_checkout_before_checkin():
    result = await attendance_service.validate_regularization(
        AsyncMock(), employee_no="WMI901", attendance_date="2026-08-19",
        check_in="18:00", check_out="09:00", reason="typo",
    )

    assert result["category"] == "VALIDATION_ERROR"


@pytest.mark.asyncio
async def test_validate_rejects_missing_reason():
    result = await attendance_service.validate_regularization(
        AsyncMock(), employee_no="WMI901", attendance_date="2026-08-19",
        check_in="09:00", check_out="18:00", reason="   ",
    )

    assert result["category"] == "VALIDATION_ERROR"


@pytest.mark.asyncio
async def test_validate_conflicts_on_existing_pending_request(monkeypatch):
    monkeypatch.setattr(attendance_repository, "has_pending_regularization", AsyncMock(return_value=True))

    result = await attendance_service.validate_regularization(
        AsyncMock(), employee_no="WMI901", attendance_date="2026-08-19",
        check_in="09:00", check_out="18:00", reason="forgot to punch out",
    )

    assert result["category"] == "CONFLICT"


@pytest.mark.asyncio
async def test_submit_refuses_mismatched_confirmation_token():
    result = await attendance_service.submit_regularization(
        AsyncMock(), employee_no="WMI901", attendance_date="2026-08-19",
        check_in="09:00", check_out="18:00", reason="forgot to punch out",
        confirmation_token="wrong-token",
    )

    assert result["category"] == "VALIDATION_ERROR"
    assert "does not match" in result["reason"]


@pytest.mark.asyncio
async def test_submit_succeeds_with_matching_token(monkeypatch):
    monkeypatch.setattr(attendance_repository, "has_pending_regularization", AsyncMock(return_value=False))
    create_mock = AsyncMock(return_value={"id": 1, "status": "PENDING"})
    monkeypatch.setattr(attendance_repository, "create_regularization_request", create_mock)

    validated = await attendance_service.validate_regularization(
        AsyncMock(), employee_no="WMI901", attendance_date="2026-08-19",
        check_in="09:00", check_out="18:00", reason="forgot to punch out",
    )
    result = await attendance_service.submit_regularization(
        AsyncMock(), employee_no="WMI901", attendance_date="2026-08-19",
        check_in="09:00", check_out="18:00", reason="forgot to punch out",
        confirmation_token=validated["confirmation_token"],
    )

    assert result["category"] == "SUCCESS"
    create_mock.assert_awaited_once()


@pytest.mark.asyncio
async def test_approve_applies_regularization_to_attendance_record(monkeypatch):
    monkeypatch.setattr(attendance_repository, "get_regularization_request", AsyncMock(return_value={
        "id": 5, "employee_no": "WMI901", "status": "PENDING",
        "requested_check_in": "09:00", "requested_check_out": "18:00",
    }))
    monkeypatch.setattr(attendance_repository, "transition_regularization_status", AsyncMock(return_value={
        "id": 5, "employee_no": "WMI901", "status": "APPROVED",
        "requested_check_in": "09:00", "requested_check_out": "18:00",
        "attendance_date": "2026-08-19",
    }))
    apply_mock = AsyncMock()
    monkeypatch.setattr(attendance_repository, "apply_regularization_to_record", apply_mock)

    result = await attendance_service.approve_regularization(AsyncMock(), approver_employee_no="WMI839", request_id=5)

    assert result["category"] == "SUCCESS"
    apply_mock.assert_awaited_once()


@pytest.mark.asyncio
async def test_withdraw_not_found_for_someone_elses_request(monkeypatch):
    monkeypatch.setattr(attendance_repository, "get_regularization_request", AsyncMock(return_value={
        "id": 5, "employee_no": "SOMEONE_ELSE", "status": "PENDING",
    }))

    result = await attendance_service.withdraw_regularization(AsyncMock(), employee_no="WMI901", request_id=5)

    assert result["category"] == "NOT_FOUND"
