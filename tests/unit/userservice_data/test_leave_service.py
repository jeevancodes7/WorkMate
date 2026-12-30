"""services/leave_service/service.py -- validate/submit confirmation-token contract, business-rule checks, and
the NOT_FOUND-for-both-cases enumeration guard."""
from unittest.mock import AsyncMock

import pytest

from services.leave_service import repository as leave_repository
from services.leave_service import service as leave_service


@pytest.mark.asyncio
async def test_get_leave_types_returns_authoritative_catalog(monkeypatch):
    monkeypatch.setattr(leave_repository, "get_leave_types", AsyncMock(return_value=[
        {"name": "casual_leave", "default_annual_days": 6.0, "requires_approval": True},
    ]))

    result = await leave_service.get_leave_types(AsyncMock())

    assert result["category"] == "SUCCESS"
    assert result["leave_types"][0]["name"] == "casual_leave"


@pytest.mark.asyncio
async def test_get_own_calendar_returns_entries_in_range(monkeypatch):
    monkeypatch.setattr(leave_repository, "get_own_calendar", AsyncMock(return_value=[
        {"id": 1, "employee_no": "WMI901", "leave_type": "casual_leave", "start_date": "2026-09-15", "end_date": "2026-09-15", "status": "APPROVED"},
    ]))

    result = await leave_service.get_own_calendar(AsyncMock(), "WMI901", "2026-09-01", "2026-09-30")

    assert result["category"] == "SUCCESS"
    assert len(result["entries"]) == 1


@pytest.mark.asyncio
async def test_get_holidays_returns_entries_in_range(monkeypatch):
    monkeypatch.setattr(leave_repository, "get_holidays", AsyncMock(return_value=[
        {"id": 1, "holiday_date": "2026-10-02", "name": "Gandhi Jayanti", "location": None},
    ]))

    result = await leave_service.get_holidays(AsyncMock(), "2026-10-01", "2026-10-31")

    assert result["category"] == "SUCCESS"
    assert result["holidays"][0]["name"] == "Gandhi Jayanti"


@pytest.mark.asyncio
async def test_validate_response_matches_spec_structured_shape(monkeypatch):
    """Spec §9's Validation Tool contract: valid, validation_errors,
    warnings, required_missing_fields, eligible, action_summary."""
    monkeypatch.setattr(leave_repository, "leave_type_exists", AsyncMock(return_value=True))
    monkeypatch.setattr(leave_repository, "has_overlapping_request", AsyncMock(return_value=False))
    monkeypatch.setattr(leave_repository, "get_balance", AsyncMock(return_value={
        "leave_type": "casual_leave", "year": 2026, "granted": 6, "consumed": 2, "available": 4,
    }))

    result = await leave_service.validate_request(
        AsyncMock(), employee_no="WMI901", leave_type="casual_leave",
        start_date="2026-09-01", end_date="2026-09-01", session_type="full_day",
    )

    for key in ("valid", "validation_errors", "warnings", "required_missing_fields", "eligible", "action_summary"):
        assert key in result
    assert result["eligible"] is True
    assert result["validation_errors"] == []
    assert "casual_leave" in result["action_summary"]


@pytest.mark.asyncio
async def test_validate_failure_matches_spec_structured_shape(monkeypatch):
    monkeypatch.setattr(leave_repository, "leave_type_exists", AsyncMock(return_value=False))
    monkeypatch.setattr(leave_repository, "get_leave_types", AsyncMock(return_value=[]))

    result = await leave_service.validate_request(
        AsyncMock(), employee_no="WMI901", leave_type="not_a_type",
        start_date="2026-09-01", end_date="2026-09-01", session_type="full_day",
    )

    assert result["eligible"] is False
    assert result["valid"] is False
    assert len(result["validation_errors"]) == 1


@pytest.mark.asyncio
async def test_validate_computes_a_stable_confirmation_token(monkeypatch):
    monkeypatch.setattr(leave_repository, "leave_type_exists", AsyncMock(return_value=True))
    monkeypatch.setattr(leave_repository, "has_overlapping_request", AsyncMock(return_value=False))
    monkeypatch.setattr(leave_repository, "get_balance", AsyncMock(return_value={
        "leave_type": "casual_leave", "year": 2026, "granted": 6, "consumed": 2, "available": 4,
    }))

    result = await leave_service.validate_request(
        AsyncMock(), employee_no="WMI901", leave_type="casual_leave",
        start_date="2026-09-01", end_date="2026-09-01", session_type="full_day",
    )

    assert result["category"] == "SUCCESS"
    assert result["valid"] is True
    assert result["days_count"] == 1.0
    assert result["balance_after"] == 3.0
    assert len(result["confirmation_token"]) == 16


@pytest.mark.asyncio
async def test_validate_rejects_insufficient_balance(monkeypatch):
    monkeypatch.setattr(leave_repository, "leave_type_exists", AsyncMock(return_value=True))
    monkeypatch.setattr(leave_repository, "has_overlapping_request", AsyncMock(return_value=False))
    monkeypatch.setattr(leave_repository, "get_balance", AsyncMock(return_value={
        "leave_type": "casual_leave", "year": 2026, "granted": 6, "consumed": 5.5, "available": 0.5,
    }))

    result = await leave_service.validate_request(
        AsyncMock(), employee_no="WMI901", leave_type="casual_leave",
        start_date="2026-09-01", end_date="2026-09-02", session_type="full_day",
    )

    assert result["category"] == "BUSINESS_RULE_FAILURE"
    assert result["valid"] is False


@pytest.mark.asyncio
async def test_validate_rejects_overlapping_request(monkeypatch):
    monkeypatch.setattr(leave_repository, "leave_type_exists", AsyncMock(return_value=True))
    monkeypatch.setattr(leave_repository, "has_overlapping_request", AsyncMock(return_value=True))

    result = await leave_service.validate_request(
        AsyncMock(), employee_no="WMI901", leave_type="casual_leave",
        start_date="2026-09-01", end_date="2026-09-01", session_type="full_day",
    )

    assert result["category"] == "CONFLICT"


@pytest.mark.asyncio
async def test_validate_rejects_half_day_spanning_multiple_days(monkeypatch):
    monkeypatch.setattr(leave_repository, "leave_type_exists", AsyncMock(return_value=True))

    result = await leave_service.validate_request(
        AsyncMock(), employee_no="WMI901", leave_type="casual_leave",
        start_date="2026-09-01", end_date="2026-09-02", session_type="first_half",
    )

    assert result["category"] == "VALIDATION_ERROR"


@pytest.mark.asyncio
async def test_submit_refuses_mismatched_confirmation_token(monkeypatch):
    result = await leave_service.submit_request(
        AsyncMock(), employee_no="WMI901", leave_type="casual_leave",
        start_date="2026-09-01", end_date="2026-09-01", session_type="full_day",
        reason="trip", confirmation_token="not-the-real-token",
    )

    assert result["category"] == "VALIDATION_ERROR"
    assert "does not match" in result["reason"]


@pytest.mark.asyncio
async def test_submit_succeeds_with_matching_token_from_validate(monkeypatch):
    monkeypatch.setattr(leave_repository, "leave_type_exists", AsyncMock(return_value=True))
    monkeypatch.setattr(leave_repository, "has_overlapping_request", AsyncMock(return_value=False))
    monkeypatch.setattr(leave_repository, "get_balance", AsyncMock(return_value={
        "leave_type": "casual_leave", "year": 2026, "granted": 6, "consumed": 2, "available": 4,
    }))
    create_mock = AsyncMock(return_value={"id": 1, "status": "PENDING"})
    monkeypatch.setattr(leave_repository, "create_request", create_mock)

    validated = await leave_service.validate_request(
        AsyncMock(), employee_no="WMI901", leave_type="casual_leave",
        start_date="2026-09-01", end_date="2026-09-01", session_type="full_day",
    )
    result = await leave_service.submit_request(
        AsyncMock(), employee_no="WMI901", leave_type="casual_leave",
        start_date="2026-09-01", end_date="2026-09-01", session_type="full_day",
        reason="trip", confirmation_token=validated["confirmation_token"],
    )

    assert result["category"] == "SUCCESS"
    create_mock.assert_awaited_once()


@pytest.mark.asyncio
async def test_withdraw_not_found_for_someone_elses_request(monkeypatch):
    """NOT_FOUND for both "doesn't exist" and "not yours" -- deliberately,
    to avoid leave-request-ID enumeration (see leave_service's own docstring,
    the opposite of the Employee agent's search precedent)."""
    monkeypatch.setattr(leave_repository, "get_request", AsyncMock(return_value={
        "id": 5, "employee_no": "SOMEONE_ELSE", "status": "PENDING",
    }))

    result = await leave_service.withdraw_request(AsyncMock(), employee_no="WMI901", request_id=5)

    assert result["category"] == "NOT_FOUND"


@pytest.mark.asyncio
async def test_withdraw_conflict_when_no_longer_pending(monkeypatch):
    monkeypatch.setattr(leave_repository, "get_request", AsyncMock(return_value={
        "id": 5, "employee_no": "WMI901", "status": "PENDING",
    }))
    monkeypatch.setattr(leave_repository, "transition_status", AsyncMock(return_value=None))

    result = await leave_service.withdraw_request(AsyncMock(), employee_no="WMI901", request_id=5)

    assert result["category"] == "CONFLICT"


@pytest.mark.asyncio
async def test_cancel_restores_balance_on_success(monkeypatch):
    monkeypatch.setattr(leave_repository, "get_request", AsyncMock(return_value={
        "id": 5, "employee_no": "WMI901", "status": "APPROVED",
    }))
    monkeypatch.setattr(leave_repository, "transition_status", AsyncMock(return_value={
        "id": 5, "employee_no": "WMI901", "status": "CANCELLED",
        "leave_type": "casual_leave", "start_date": "2026-09-01", "days_count": 1.0,
    }))
    restore_mock = AsyncMock()
    monkeypatch.setattr(leave_repository, "restore_balance", restore_mock)

    result = await leave_service.cancel_request(AsyncMock(), employee_no="WMI901", request_id=5)

    assert result["category"] == "SUCCESS"
    restore_mock.assert_awaited_once()


@pytest.mark.asyncio
async def test_approve_consumes_balance_on_success(monkeypatch):
    monkeypatch.setattr(leave_repository, "get_request", AsyncMock(return_value={
        "id": 5, "employee_no": "WMI901", "status": "PENDING",
    }))
    monkeypatch.setattr(leave_repository, "transition_status", AsyncMock(return_value={
        "id": 5, "employee_no": "WMI901", "status": "APPROVED",
        "leave_type": "casual_leave", "start_date": "2026-09-01", "days_count": 1.0,
    }))
    consume_mock = AsyncMock()
    monkeypatch.setattr(leave_repository, "consume_balance", consume_mock)

    result = await leave_service.approve_request(AsyncMock(), approver_employee_no="WMI839", request_id=5)

    assert result["category"] == "SUCCESS"
    consume_mock.assert_awaited_once()


@pytest.mark.asyncio
async def test_approve_conflict_when_already_decided(monkeypatch):
    monkeypatch.setattr(leave_repository, "get_request", AsyncMock(return_value={
        "id": 5, "employee_no": "WMI901", "status": "PENDING",
    }))
    monkeypatch.setattr(leave_repository, "transition_status", AsyncMock(return_value=None))

    result = await leave_service.approve_request(AsyncMock(), approver_employee_no="WMI839", request_id=5)

    assert result["category"] == "CONFLICT"
