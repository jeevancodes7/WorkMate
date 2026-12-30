"""is_target_in_scope() -- RBAC + reporting-hierarchy scope check (BR-EI-003..007)."""
from security.keycloak_integration.authorization import is_target_in_scope


def _claims(role, employee_id="E1", department="Engineering"):
    return {"role": role, "employee_id": employee_id, "department": department}


def test_employee_self_lookup_allowed():
    assert is_target_in_scope(_claims("employee"), None, None) is True
    assert is_target_in_scope(_claims("employee", employee_id="E1"), "E1", None) is True


def test_employee_other_employee_denied():
    assert is_target_in_scope(_claims("employee"), "E999", None) is False


def test_manager_in_hierarchy_allowed():
    claims = _claims("manager", employee_id="M1")
    hierarchy_context = {"target_department": "X", "target_cost_centre": "Y", "manager_chain": ["M1", "M0"]}
    assert is_target_in_scope(claims, "E42", hierarchy_context) is True


def test_manager_outside_hierarchy_denied():
    claims = _claims("manager", employee_id="M1")
    hierarchy_context = {"target_department": "X", "target_cost_centre": "Y", "manager_chain": ["M9", "M0"]}
    assert is_target_in_scope(claims, "E42", hierarchy_context) is False


def test_manager_without_hierarchy_context_fails_closed():
    claims = _claims("manager", employee_id="M1")
    assert is_target_in_scope(claims, "E42", None) is False


def test_hod_same_department_non_report_denied():
    """HOD no longer has "department" scope at all -- per the business-rule confirmation that an HOD's access
    must be bounded strictly by their reporting hierarchy."""
    claims = _claims("hod", department="Engineering")
    hierarchy_context = {"target_department": "Engineering", "target_cost_centre": "Y", "manager_chain": []}
    assert is_target_in_scope(claims, "E42", hierarchy_context) is False


def test_hod_same_department_indirect_report_allowed():
    """The flip side of the test above -- same department, but the target genuinely IS in the HOD's reporting
    hierarchy, at an INDIRECT depth (not position 0 in manager_chain, i.e. not a direct report -- a
    report-of-a-report)."""
    claims = _claims("hod", employee_id="H1", department="Engineering")
    hierarchy_context = {
        "target_department": "Engineering", "target_cost_centre": "Y",
        "manager_chain": ["M_DIRECT", "H1", "M0"],
    }
    assert is_target_in_scope(claims, "E42", hierarchy_context) is True


def test_hod_peer_department_denied():
    claims = _claims("hod", department="Engineering")
    hierarchy_context = {"target_department": "Sales", "target_cost_centre": "Y", "manager_chain": []}
    assert is_target_in_scope(claims, "E42", hierarchy_context) is False


def test_hod_own_direct_report_in_a_different_department_allowed():
    """Live regression 2026-09-10: a real HOD (heading "Project Management") was denied access to their own
    direct report, because GreytHR records that employee's department as "Software Development" -- a real,
    legitimate org-data quirk."""
    claims = _claims("hod", employee_id="H1", department="Project Management")
    hierarchy_context = {
        "target_department": "Software Development", "target_cost_centre": "Y",
        "manager_chain": ["H1", "M0"],
    }
    assert is_target_in_scope(claims, "E42", hierarchy_context) is True


def test_hod_peer_department_and_not_their_manager_denied():
    """The fix must not blur into "any HOD can see anyone" -- a different
    department AND not in the HOD's own manager chain stays denied."""
    claims = _claims("hod", employee_id="H1", department="Project Management")
    hierarchy_context = {
        "target_department": "Sales", "target_cost_centre": "Y",
        "manager_chain": ["M9", "M0"],
    }
    assert is_target_in_scope(claims, "E42", hierarchy_context) is False


def test_hr_executive_org_wide_allowed_without_hierarchy_context():
    for role in ("hr", "executive"):
        assert is_target_in_scope(_claims(role), "E999", None) is True


def test_self_lookup_takes_priority_even_with_denying_hierarchy_context():
    claims = _claims("employee", employee_id="E1")
    hierarchy_context = {"target_department": "Other", "target_cost_centre": "Z", "manager_chain": []}
    assert is_target_in_scope(claims, "E1", hierarchy_context) is True


# Complete role x scope matrix. Required matrix: employee = own manager = own + team hod = own + team hr = own +
# team + department + organization executive = own + team + department + organization

def test_manager_self_lookup_allowed():
    """Manager's OWN scope -- previously untested even though _scope_own
    applies to every role; self-access must never depend on a hierarchy
    check succeeding."""
    claims = _claims("manager", employee_id="M1")
    assert is_target_in_scope(claims, "M1", None) is True


def test_manager_denied_organization_wide_target():
    """Manager must NOT have organization-wide access -- a target with no relationship to the manager at all
    (different department, not in manager_chain) is denied, the same as any other out-of-scope target."""
    claims = _claims("manager", employee_id="M1", department="Engineering")
    hierarchy_context = {"target_department": "Sales", "target_cost_centre": "Z", "manager_chain": ["M9"]}
    assert is_target_in_scope(claims, "E999", hierarchy_context) is False


def test_manager_same_department_but_not_their_team_denied():
    """Manager scope must NOT include "department" at all -- an arbitrary
    same-department colleague who is not in the manager's own reporting
    line stays denied, even though HOD would be allowed here."""
    claims = _claims("manager", employee_id="M1", department="Engineering")
    hierarchy_context = {"target_department": "Engineering", "target_cost_centre": "Z", "manager_chain": ["M9"]}
    assert is_target_in_scope(claims, "E555", hierarchy_context) is False


def test_hod_self_lookup_allowed():
    """HOD's OWN scope -- previously untested."""
    claims = _claims("hod", employee_id="H1")
    assert is_target_in_scope(claims, "H1", None) is True


def test_hod_team_member_in_a_different_department_allowed():
    """HOD's TEAM scope, isolated from department -- a direct/indirect report recorded under a DIFFERENT
    department than the HOD's own is still allowed via team membership alone."""
    claims = _claims("hod", employee_id="H1", department="Project Management")
    hierarchy_context = {
        "target_department": "Software Development", "target_cost_centre": "Z",
        "manager_chain": ["H1", "M0"],
    }
    assert is_target_in_scope(claims, "E42", hierarchy_context) is True


def test_hod_denied_true_organization_wide_target():
    """HOD must NOT have organization-wide access -- a target outside BOTH the HOD's department and their own
    team/manager_chain is denied, explicitly labeled as the organization-scope boundary."""
    claims = _claims("hod", employee_id="H1", department="Project Management")
    hierarchy_context = {
        "target_department": "Finance", "target_cost_centre": "Z",
        "manager_chain": ["M9", "M8"],
    }
    assert is_target_in_scope(claims, "E999", hierarchy_context) is False


def test_hr_self_lookup_allowed():
    claims = _claims("hr", employee_id="H1")
    assert is_target_in_scope(claims, "H1", None) is True


def test_hr_team_member_allowed():
    """HR's TEAM scope -- must be reachable independently of the
    organization-wide grant (both are true for HR, but team specifically
    must also be correctly wired, not just organization as a catch-all)."""
    claims = _claims("hr", employee_id="H1")
    hierarchy_context = {"target_department": "Other", "target_cost_centre": "Z", "manager_chain": ["H1"]}
    assert is_target_in_scope(claims, "E42", hierarchy_context) is True


def test_hr_department_member_allowed():
    claims = _claims("hr", employee_id="H1", department="Engineering")
    hierarchy_context = {"target_department": "Engineering", "target_cost_centre": "Z", "manager_chain": []}
    assert is_target_in_scope(claims, "E42", hierarchy_context) is True


def test_hr_organization_wide_target_allowed():
    """HR's ORGANIZATION scope -- a target with NO relationship to the HR caller at all."""
    claims = _claims("hr", employee_id="H1", department="Human Resources")
    assert is_target_in_scope(claims, "E999", None) is True


def test_executive_self_lookup_allowed():
    claims = _claims("executive", employee_id="X1")
    assert is_target_in_scope(claims, "X1", None) is True


def test_executive_team_member_allowed():
    claims = _claims("executive", employee_id="X1")
    hierarchy_context = {"target_department": "Other", "target_cost_centre": "Z", "manager_chain": ["X1"]}
    assert is_target_in_scope(claims, "E42", hierarchy_context) is True


def test_executive_department_member_allowed():
    claims = _claims("executive", employee_id="X1", department="Executive Leadership")
    hierarchy_context = {"target_department": "Executive Leadership", "target_cost_centre": "Z", "manager_chain": []}
    assert is_target_in_scope(claims, "E42", hierarchy_context) is True


def test_executive_organization_wide_target_allowed():
    claims = _claims("executive", employee_id="X1", department="Executive Leadership")
    assert is_target_in_scope(claims, "E999", None) is True


def test_none_target_identity_only_short_circuit_applies_to_every_role():
    """The `target_employee_no is None` bootstrap short-circuit (chat.py's
    session-identity verification, no employee record involved) must be
    role-independent -- previously only exercised for "employee"."""
    for role in ("employee", "manager", "hod", "hr", "executive"):
        assert is_target_in_scope(_claims(role), None, None) is True
