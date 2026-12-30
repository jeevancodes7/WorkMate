"""Regression guard for a bug report ("Bug 1"): a manager/HOD was denied access to their own confirmed direct
reports immediately after a direct-reports LISTING query (for the same requester) correctly returned those same
people."""
from security.keycloak_integration.authorization import is_target_in_scope

# Mirrors the real local-DB chain this bug was reported against exactly:
# WMI839 -> WMI896 -> WMI901 -> WMI895 -> WMI905 -> WMI930 (a 6-level chain),
# all in the same department, exactly like the real data.
_FIXTURE = {
    "WMI839": {"reporting_manager_id": None, "department": "Software Development"},
    "WMI896": {"reporting_manager_id": "WMI839", "department": "Software Development"},
    "WMI901": {"reporting_manager_id": "WMI896", "department": "Software Development"},
    "WMI895": {"reporting_manager_id": "WMI901", "department": "Software Development"},
    "WMI921": {"reporting_manager_id": "WMI901", "department": "Software Development"},
    "WMI905": {"reporting_manager_id": "WMI895", "department": "Software Development"},
    "WMI930": {"reporting_manager_id": "WMI905", "department": "Software Development"},
    # A genuinely unrelated employee, different department -- for the
    # "must still deny" side of the consistency check.
    "WMS0062": {"reporting_manager_id": None, "department": "Executive Leadership"},
}


def _direct_reports_of(manager_no: str) -> list[str]:
    """Mirrors employee_repository.py's _DIRECT_REPORTS_SQL: every row whose
    reporting_manager_id equals the target -- the same query that powers
    the "who reports to me" listing."""
    return [emp for emp, row in _FIXTURE.items() if row["reporting_manager_id"] == manager_no]


def _manager_chain_of(employee_no: str) -> list[str]:
    """Mirrors employee_repository.py's _MANAGER_CHAIN_SQL: walk
    reporting_manager_id upward from the target until it runs out."""
    chain = []
    current = _FIXTURE[employee_no]["reporting_manager_id"]
    while current is not None:
        chain.append(current)
        current = _FIXTURE[current]["reporting_manager_id"]
    return chain


def test_manager_role_agrees_with_direct_reports_listing_for_every_report_at_every_depth():
    """For EVERY employee in the fixture, is_target_in_scope(manager) must agree with the direct-reports
    listing: everyone reachable by walking reporting_manager_id downward."""
    for requester in _FIXTURE:
        claims = {"role": "manager", "employee_id": requester}
        # Build the requester's full downward subtree by repeatedly walking
        # direct_reports -- exactly what "who reports to me" (recursively
        # followed) would surface.
        subtree, frontier = set(), _direct_reports_of(requester)
        while frontier:
            subtree.update(frontier)
            frontier = [r for m in frontier for r in _direct_reports_of(m)]

        for target in _FIXTURE:
            if target == requester:
                continue
            hierarchy_context = {"manager_chain": _manager_chain_of(target)}
            allowed = is_target_in_scope(claims, target, hierarchy_context)
            expected = target in subtree
            assert allowed == expected, (
                f"requester={requester} target={target}: "
                f"is_target_in_scope()={allowed} but direct-reports-derived subtree says {expected}"
            )


def test_hod_role_allows_the_bug_reports_exact_scenario_via_hierarchy_now():
    """The exact scenario from the original bug report: WMI901 (hod) must be allowed to look up WMI895 and
    WMI921."""
    claims = {"role": "hod", "employee_id": "WMI901"}
    for target in ("WMI895", "WMI921"):
        hierarchy_context = {"manager_chain": _manager_chain_of(target)}
        assert is_target_in_scope(claims, target, hierarchy_context) is True


def test_hod_role_denies_a_same_department_employee_with_no_reporting_relationship():
    """Replaces the old department-based denial test -- HOD no longer has department scope at all, so the
    operative guarantee now is: a SAME- department target with NO reporting relationship."""
    claims = {"role": "hod", "employee_id": "WMI901", "department": "Software Development"}
    # WMI839 is the ROOT of the chain (WMI901's own manager's manager) --
    # same department, but WMI901 is not upstream of WMI839 in any sense.
    hierarchy_context = {"target_department": "Software Development", "manager_chain": _manager_chain_of("WMI839")}
    assert is_target_in_scope(claims, "WMI839", hierarchy_context) is False


def test_hod_role_still_denies_a_genuinely_unrelated_different_department_target():
    """A target with neither a department match nor any reporting
    relationship is denied -- the baseline out-of-scope case, unaffected by
    the business-rule change."""
    claims = {"role": "hod", "employee_id": "WMI901", "department": "Software Development"}
    hierarchy_context = {"target_department": _FIXTURE["WMS0062"]["department"], "manager_chain": []}
    assert is_target_in_scope(claims, "WMS0062", hierarchy_context) is False


def test_manager_role_still_denies_upward_and_unrelated():
    """Confirms the manager-role consistency check's contrapositive: an
    ancestor (own manager, upward) and a lateral relative (not in the
    requester's downward subtree) must still be denied."""
    claims = {"role": "manager", "employee_id": "WMI895"}
    # WMI901 is WMI895's own manager (upward) -- WMI895's downward subtree
    # (WMI905, WMI930) does not include WMI901.
    upward_hierarchy_context = {"manager_chain": _manager_chain_of("WMI901")}
    assert is_target_in_scope(claims, "WMI901", upward_hierarchy_context) is False
