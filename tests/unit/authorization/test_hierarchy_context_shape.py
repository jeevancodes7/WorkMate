"""Verification: agent.py (agentservice) builds hierarchy_context as {"target_department": ...,
"target_cost_centre": ..., "manager_chain": [...]} (see
agentservice/app/agents/employee/agent.py::_fetch_hierarchy_context)."""
from app.api.routes.authorize import HierarchyContext
from security.keycloak_integration.authorization import is_target_in_scope


def _as_agent_would_build_it(result: dict) -> dict:
    """Mirrors agentservice/app/agents/employee/agent.py::_fetch_hierarchy_context's
    return statement exactly."""
    return {
        "target_department": result.get("target_department"),
        "target_cost_centre": result.get("target_cost_centre"),
        "manager_chain": result.get("manager_chain", []),
    }


def test_full_hierarchy_context_parses_with_no_fields_dropped():
    built = _as_agent_would_build_it({
        "target_department": "Engineering",
        "target_cost_centre": "CC-42",
        "manager_chain": ["M1", "M0"],
    })

    hc = HierarchyContext(**built)

    assert hc.model_dump() == built


def test_hierarchy_context_missing_department_and_cost_centre_still_parses():
    """The realistic case while mcpservice's real schema is still parked:
    result.get(...) returns None for keys mcpservice's stub doesn't produce."""
    built = _as_agent_would_build_it({"manager_chain": ["M1"]})

    hc = HierarchyContext(**built)  # must NOT raise

    assert hc.target_department is None
    assert hc.target_cost_centre is None
    assert hc.manager_chain == ["M1"]


def test_is_target_in_scope_reads_the_same_field_names_authorize_route_sends():
    """Confirms is_target_in_scope() actually reads manager_chain -- the exact key HierarchyContext.model_dump()
    produces -- not some other key name."""
    built = _as_agent_would_build_it({
        "target_department": "Engineering",
        "manager_chain": ["M1"],
    })
    hc = HierarchyContext(**built)
    hierarchy_context = hc.model_dump()

    claims_manager_in_chain = {"role": "manager", "employee_id": "M1", "department": "Sales"}
    assert is_target_in_scope(claims_manager_in_chain, "E42", hierarchy_context) is True

    # Matching department alone no longer grants HOD access -- H1 is not in
    # manager_chain here, so this must now be denied.
    claims_hod_matching_dept_but_not_in_chain = {"role": "hod", "employee_id": "H1", "department": "Engineering"}
    assert is_target_in_scope(claims_hod_matching_dept_but_not_in_chain, "E42", hierarchy_context) is False

    # HOD in the chain (via manager_chain, not department) is still allowed.
    claims_hod_in_chain = {"role": "hod", "employee_id": "M1", "department": "Sales"}
    assert is_target_in_scope(claims_hod_in_chain, "E42", hierarchy_context) is True

    claims_hod_missing_dept_because_none = {"role": "hod", "employee_id": "H1", "department": "Engineering"}
    hc_missing = HierarchyContext(**_as_agent_would_build_it({"manager_chain": []}))
    assert is_target_in_scope(claims_hod_missing_dept_because_none, "E42", hc_missing.model_dump()) is False