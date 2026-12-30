"""Who may see what: the shared permission helpers, and that no write tool exists."""
import httpx
import pytest

from app.agents.shared import access
from agentservice.app.agents.employee import policies, prompts, tools


def test_employee_agent_has_no_write_tools():
    write_ops = {"create_employee", "update_employee", "delete_employee", "transfer_employee", "promote_employee"}
    assert not (write_ops & set(dir(tools)))


@pytest.mark.asyncio
async def test_authorize_helper_denies_based_on_response_body_not_status_code(monkeypatch):
    """The real risk: userservice's /authorize returns HTTP 200 for BOTH allow and deny decisions (a denial is a
    decision, not an auth failure -- see userservice/app/api/routes/authorize.py)."""

    def _handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/authorize"
        return httpx.Response(
            200,
            json={"claims": {"role": "Employee"}, "allowed": False, "allowed_fields": None, "record": None},
        )

    transport = httpx.MockTransport(_handler)
    real_async_client = httpx.AsyncClient

    def _client_with_mock_transport(*args, **kwargs):
        kwargs["transport"] = transport
        kwargs["base_url"] = "http://userservice.test"  # USERSERVICE_URL is unset (None) in this env
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", _client_with_mock_transport)

    result = await access.authorize("E999", None, "tok123")

    assert result["allowed"] is False


def test_resolve_department_scope_denies_named_department_for_manager_employee_and_hod():
    """HOD joins manager/employee in getting NO department scope at all -- per the business-rule confirmation
    that an HOD's access must be bounded strictly by their reporting hierarchy, not a flat department-string
    match."""
    for role in ("manager", "employee", "hod"):
        department, allowed = access.resolve_department_scope(role, "Executive Leadership",
        )
        assert allowed is False
        assert department is None


def test_resolve_department_scope_denies_manager_employee_and_hod_even_for_their_own_department():
    """Live regression 2026-08-28: a manager asking "show the employees in my department" got the WHOLE
    department (10 people, including their own manager and peers who don't report to them)."""
    for role in ("manager", "employee", "hod"):
        # Explicitly naming their own department.
        department, allowed = access.resolve_department_scope(role, "Software Development",
        )
        assert allowed is False
        assert department is None
        # Self-referential "my department" (no department named at all).
        department, allowed = access.resolve_department_scope(role, None,
        )
        assert allowed is False
        assert department is None


def test_resolve_department_scope_org_wide_roles_allow_any_named_department():
    for role in ("hr", "executive"):
        department, allowed = access.resolve_department_scope(role, "Executive Leadership",
        )
        assert allowed is True
        assert department == "Executive Leadership"


def test_hc_field_names_match_userservice():
    """Regression guard: agentservice's mirrored HC field list must never drift from the authoritative one in
    security/keycloak_integration/ authorization.py (see policies.py docstring)."""
    userservice_hc = {"bank_account", "salary", "compensation"}
    assert policies.HIGHLY_CONFIDENTIAL_FIELDS == userservice_hc


# extract_entity_think's bounded entity-extraction self-loop (the diagram's "Extract Entity (Think) <-> LLM-call
# loop" edge).

