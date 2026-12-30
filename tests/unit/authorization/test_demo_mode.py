"""No-login mode: the bearer value is a synthetic employee number."""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from libs import synthetic_org
from security.keycloak_integration import authorization

client = TestClient(app)


def _authorize(token, target=None, chain=()):
    return client.post("/authorize", headers={"Authorization": f"Bearer {token}"}, json={
        "target_employee_no": target, "hierarchy_context": {"manager_chain": list(chain)}})


def test_demo_identities_do_not_work_unless_switched_on(monkeypatch):
    monkeypatch.setattr(authorization, "DEMO_MODE", False)
    monkeypatch.setattr(authorization, "_jwks_cache", {"keys": []})
    monkeypatch.setattr(authorization, "_jwks_fetched_at", float("inf"))
    assert client.get("/demo/people").status_code == 404
    assert _authorize("SYN1002").status_code == 401


def test_each_person_gets_their_own_roles_access(monkeypatch):
    monkeypatch.setattr(authorization, "DEMO_MODE", True)
    people = client.get("/demo/people").json()
    assert [p["role"] for p in people] == ["employee", "manager", "hod", "hr", "executive"]
    employee, manager, hod, hr, ceo = (p["employee_no"] for p in people)

    assert _authorize(employee, employee).json()["allowed"] is True
    assert _authorize(employee, manager).json()["allowed"] is False
    assert _authorize(manager, employee, chain=[manager, hod]).json()["allowed"] is True
    assert _authorize(manager, hr).json()["allowed"] is False
    assert _authorize(hr, manager).json()["allowed"] is True
    assert _authorize("SYN9999").status_code == 401


def test_the_org_is_consistent():
    people = synthetic_org.people()
    numbers = {p.employee_no for p in people}
    assert len(numbers) == len({p.name for p in people}) == synthetic_org.HEADCOUNT
    assert all(p.manager_no in numbers for p in people[1:])
