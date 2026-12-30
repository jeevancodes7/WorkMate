"""POST /authorize route — status codes and response shape, with authorize_and_filter monkeypatched so no real
token/network is needed."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes import authorize as authorize_route
from security.keycloak_integration import authorization
from security.keycloak_integration.authorization import TokenValidationError


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(authorize_route.router, prefix="/authorize")
    return TestClient(app)


def test_authorize_missing_header_returns_401(client):
    resp = client.post("/authorize", json={})
    assert resp.status_code == 401


def test_authorize_allowed_returns_claims_and_allowed_fields(client, monkeypatch):
    async def _fake_authorize_and_filter(token, target_employee_no=None, hierarchy_context=None, record=None):
        assert token == "abc123"
        return {
            "claims": {"role": "Manager", "employee_id": "E123"},
            "allowed": True,
            "allowed_fields": ["department", "name"],
            "record": record,
        }

    monkeypatch.setattr(authorization, "authorize_and_filter", _fake_authorize_and_filter)

    resp = client.post(
        "/authorize",
        json={"record": {"name": "Jane", "salary": 100000}},
        headers={"Authorization": "Bearer abc123"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["claims"]["role"] == "Manager"
    assert body["allowed"] is True
    assert body["allowed_fields"] == ["department", "name"]
    assert body["record"] == {"name": "Jane", "salary": 100000}


def test_authorize_denied_returns_no_allowed_fields_or_record(client, monkeypatch):
    async def _fake_authorize_and_filter(token, target_employee_no=None, hierarchy_context=None, record=None):
        return {"claims": {"role": "Employee", "employee_id": "E1"}, "allowed": False, "allowed_fields": None, "record": None}

    monkeypatch.setattr(authorization, "authorize_and_filter", _fake_authorize_and_filter)

    resp = client.post(
        "/authorize",
        json={"target_employee_no": "E999"},
        headers={"Authorization": "Bearer abc123"},
    )
    assert resp.status_code == 200  # denial is a decision, not an auth failure
    body = resp.json()
    assert body["allowed"] is False
    assert body["allowed_fields"] is None
    assert body["record"] is None


def test_authorize_passes_target_and_hierarchy_context_through(client, monkeypatch):
    captured = {}

    async def _fake_authorize_and_filter(token, target_employee_no=None, hierarchy_context=None, record=None):
        captured["target_employee_no"] = target_employee_no
        captured["hierarchy_context"] = hierarchy_context
        return {"claims": {}, "allowed": True, "allowed_fields": [], "record": None}

    monkeypatch.setattr(authorization, "authorize_and_filter", _fake_authorize_and_filter)

    resp = client.post(
        "/authorize",
        json={
            "target_employee_no": "E999",
            "hierarchy_context": {
                "target_department": "Engineering",
                "target_cost_centre": "CC-1",
                "manager_chain": ["E100", "E200"],
            },
        },
        headers={"Authorization": "Bearer abc123"},
    )
    assert resp.status_code == 200
    assert captured["target_employee_no"] == "E999"
    assert captured["hierarchy_context"] == {
        "target_department": "Engineering",
        "target_cost_centre": "CC-1",
        "manager_chain": ["E100", "E200"],
    }


def test_authorize_invalid_token_returns_401(client, monkeypatch):
    async def _fake_authorize_and_filter(token, target_employee_no=None, hierarchy_context=None, record=None):
        raise TokenValidationError("bad token")

    monkeypatch.setattr(authorization, "authorize_and_filter", _fake_authorize_and_filter)

    resp = client.post("/authorize", json={}, headers={"Authorization": "Bearer badtoken"})
    assert resp.status_code == 401