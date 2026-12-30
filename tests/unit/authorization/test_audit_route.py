"""POST /audit (create) and PATCH /audit/{id} (complete) -- audit_writer
mocked so no real Postgres/session is needed. Mounts just the audit router
in a minimal test app, matching the authorize-route test pattern."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes import audit as audit_route
from app.audit import audit_writer
from app.db.postgres import get_session


async def _fake_get_session():
    yield None


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(audit_route.router, prefix="/audit")
    app.dependency_overrides[get_session] = _fake_get_session
    return TestClient(app)


def test_create_audit_returns_new_id(client, monkeypatch):
    async def _fake_write(session, record):
        assert record["authorization_result"] == "PENDING"
        return 7

    monkeypatch.setattr(audit_writer, "write", _fake_write)

    resp = client.post(
        "/audit",
        json={"user_id": "U1", "correlation_id": "C1", "authorization_result": "PENDING"},
    )
    assert resp.status_code == 201
    assert resp.json() == {"audit_id": 7}


def test_complete_audit_success(client, monkeypatch):
    captured = {}

    async def _fake_complete(session, audit_id, **fields):
        captured["audit_id"] = audit_id
        captured["fields"] = fields
        return True

    monkeypatch.setattr(audit_writer, "complete", _fake_complete)

    resp = client.patch(
        "/audit/7",
        json={"response_category": "A", "ai_confidence_status": "VERIFIED", "authorization_result": "ALLOWED"},
    )
    assert resp.status_code == 200
    assert resp.json() == {"audit_id": 7, "status": "COMPLETE"}
    assert captured["audit_id"] == 7
    assert captured["fields"]["response_category"] == "A"
    assert captured["fields"]["authorization_result"] == "ALLOWED"


def test_complete_audit_already_complete_returns_409(client, monkeypatch):
    async def _fake_complete(session, audit_id, **fields):
        return False

    monkeypatch.setattr(audit_writer, "complete", _fake_complete)

    resp = client.patch("/audit/7", json={"response_category": "A"})
    assert resp.status_code == 409