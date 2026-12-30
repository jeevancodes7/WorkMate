"""Exhaustive access-scope verification for the hod and executive roles, across every tool_calling_tools.py
function."""
import pytest

from agentservice.app.agents.employee import tool_calling_tools
from app.agents.shared import access

HOD = {"employee_id": "HOD1", "role": "hod", "department": "Software Development"}
EXEC = {"employee_id": "EXEC1", "role": "executive", "department": "Executive Leadership"}


def _authorize_by_team(caller_id: str):
    """Mimics is_target_in_scope()'s real HOD branch as of the business-rule change -- HOD no longer has
    department scope at all, so this now mirrors Manager's own check exactly."""
    async def _authorize(target, hierarchy, token):
        allowed = hierarchy is not None and caller_id in hierarchy.get("manager_chain", [])
        return {"allowed": allowed, "allowed_fields": None}
    return _authorize


def _hierarchy_context_with_chain(manager_chain: list[str], department: str = "Software Development"):
    """`department` is deliberately the SAME string for both the allowed
    and denied cases in tests below, to prove department is no longer what
    decides the outcome -- only `manager_chain` membership does."""
    async def _fetch_hierarchy_context(target, token):
        return {"target_department": department, "target_cost_centre": None, "manager_chain": manager_chain}
    return _fetch_hierarchy_context


# ---------------------------------------------------------------------------
# get_employee_profile
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_hod_can_view_a_profile_of_their_own_indirect_report(monkeypatch):
    """Same department AND a genuine (indirect -- not position 0) report --
    allowed via team scope. Department is deliberately identical to the
    denial test below, to isolate manager_chain as the only variable."""
    monkeypatch.setattr(access, "authorize", _authorize_by_team("HOD1"))
    monkeypatch.setattr(
        tool_calling_tools, "_fetch_hierarchy_context_or_raise",
        _hierarchy_context_with_chain(["M_DIRECT", "HOD1", "M0"]),
    )

    async def _get_profile(employee_no, token=None):
        return {"profile": {"employee_id": "E2", "name": "Indirect Report"}, "last_synced_at": "unavailable"}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_employee_profile", _get_profile)

    result = await tool_calling_tools.get_employee_profile("E2", caller=HOD, token="tok")

    assert "error" not in result
    assert result["profile"]["name"] == "Indirect Report"


@pytest.mark.asyncio
async def test_hod_cannot_view_a_profile_of_a_same_department_non_report(monkeypatch):
    """Department is the SAME as the caller's own here (unlike the old version of this test, which used a
    different department) -- proving the denial now comes purely from NOT being in manager_chain, not from a
    department mismatch."""
    monkeypatch.setattr(access, "authorize", _authorize_by_team("HOD1"))
    monkeypatch.setattr(
        tool_calling_tools, "_fetch_hierarchy_context_or_raise",
        _hierarchy_context_with_chain(["SOMEONE_ELSE"], department="Software Development"),
    )

    result = await tool_calling_tools.get_employee_profile("E3", caller=HOD, token="tok")

    assert "error" in result
    assert "not authorized" in result["error"]


@pytest.mark.asyncio
async def test_executive_can_view_a_profile_in_any_department(monkeypatch):
    """NOTE: get_employee_profile doesn't short-circuit org-wide roles the way
    search_employees/count_employees/get_team_directory do -- it always calls _authorize."""
    async def _authorize(target, hierarchy, token):
        return {"allowed": True, "allowed_fields": None}

    async def _fetch_hierarchy_context(target, token):
        return None

    async def _get_profile(employee_no, token=None):
        return {"profile": {"employee_id": "E9", "name": "Anyone Anywhere"}, "last_synced_at": "unavailable"}

    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(tool_calling_tools, "_fetch_hierarchy_context_or_raise", _fetch_hierarchy_context)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_employee_profile", _get_profile)

    result = await tool_calling_tools.get_employee_profile("E9", caller=EXEC, token="tok")

    assert "error" not in result
    assert result["profile"]["name"] == "Anyone Anywhere"


# ---------------------------------------------------------------------------
# search_employees
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_hod_search_filters_by_reporting_hierarchy_per_row(monkeypatch):
    """2026-09-11: search_employees's per-row authorization now resolves every non-self target's
    hierarchy_context via ONE bulk raw_tools.get_bulk_hierarchy_context call."""
    async def _authorize(target, hierarchy, token):
        return {"allowed": hierarchy is not None and "HOD1" in hierarchy.get("manager_chain", []),
                "allowed_fields": None}

    async def _bulk_hierarchy_context(employee_nos, token=None):
        return {
            "results": {
                no: {"target_department": "Software Development",
                     "target_cost_centre": None,
                     "manager_chain": ["M_DIRECT", "HOD1", "M0"] if no == "E2" else ["SOMEONE_ELSE"]}
                for no in employee_nos
            },
            "last_synced_at": "unavailable",
        }

    async def _search(token=None, **filters):
        return {"results": [
            {"employee_id": "HOD1", "name": "Self"},
            {"employee_id": "E2", "name": "Indirect Report"},
            {"employee_id": "E3", "name": "Same Department, Not a Report"},
        ], "last_synced_at": "unavailable"}

    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _bulk_hierarchy_context)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "search_employees", _search)

    result = await tool_calling_tools.search_employees(caller=HOD, token="tok", name="a")

    ids = {row["employee_id"] for row in result["results"]}
    assert ids == {"HOD1", "E2"}
    assert result["denied_count"] == 1


@pytest.mark.asyncio
async def test_executive_search_skips_per_row_auth_entirely(monkeypatch):
    calls = []

    async def _authorize(target, hierarchy, token):
        calls.append(target)
        return {"allowed": True, "allowed_fields": None}

    async def _search(token=None, **filters):
        return {"results": [{"employee_id": f"E{i}", "name": f"Person {i}"} for i in range(30)],
                "last_synced_at": "unavailable"}

    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "search_employees", _search)

    result = await tool_calling_tools.search_employees(caller=EXEC, token="tok")

    assert calls == []
    assert len(result["results"]) == 30
    assert result["denied_count"] == 0


# ---------------------------------------------------------------------------
# get_reporting_hierarchy
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_hod_can_view_hierarchy_of_their_own_indirect_report(monkeypatch):
    monkeypatch.setattr(access, "authorize", _authorize_by_team("HOD1"))
    monkeypatch.setattr(
        tool_calling_tools, "_fetch_hierarchy_context_or_raise",
        _hierarchy_context_with_chain(["M_DIRECT", "HOD1", "M0"]),
    )

    async def _hierarchy(employee_no, token=None):
        return {"direct_reports": [{"employee_id": "E5", "name": "Report"}],
                "manager_chain_entries": [], "last_synced_at": "unavailable"}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_reporting_hierarchy", _hierarchy)

    result = await tool_calling_tools.get_reporting_hierarchy("E2", caller=HOD, token="tok")

    assert "error" not in result
    assert result["direct_reports"][0]["name"] == "Report"


@pytest.mark.asyncio
async def test_hod_cannot_view_hierarchy_of_a_same_department_non_report(monkeypatch):
    """CHANGED 2026-09-16: same department as the caller, but NOT in their
    manager_chain -- denied purely on that basis, department is no longer
    evaluated for HOD at all."""
    monkeypatch.setattr(access, "authorize", _authorize_by_team("HOD1"))
    monkeypatch.setattr(
        tool_calling_tools, "_fetch_hierarchy_context_or_raise",
        _hierarchy_context_with_chain(["SOMEONE_ELSE"], department="Software Development"),
    )

    result = await tool_calling_tools.get_reporting_hierarchy("E7", caller=HOD, token="tok")

    assert "error" in result
    assert "not authorized" in result["error"]


# ---------------------------------------------------------------------------
# get_team_directory / count_employees (shared _resolve_team_scope)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_hod_denied_their_own_named_department(monkeypatch):
    """Naming ANY department -- including the HOD's own -- is now denied outright, with an explanatory message
    directing them to ask about their own team instead. raw_tools.get_team_directory must never even be called."""
    called = False

    async def _directory(token=None, manager_no=None, department=None, **kwargs):
        nonlocal called
        called = True
        return {"entries": [], "last_synced_at": "unavailable"}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_team_directory", _directory)

    result = await tool_calling_tools.get_team_directory(caller=HOD, token="tok", department="Software Development")

    assert "error" in result
    assert "not authorized" in result["error"]
    assert called is False


@pytest.mark.asyncio
async def test_hod_denied_a_different_named_department(monkeypatch):
    result = await tool_calling_tools.get_team_directory(caller=HOD, token="tok", department="Marketing")

    assert "error" in result
    assert "not authorized" in result["error"]


@pytest.mark.asyncio
async def test_hod_unscoped_request_returns_full_reporting_tree(monkeypatch):
    """An HOD asking with no manager_no/department named gets their own FULL reporting hierarchy (any depth --
    see mcpservice's _scoped_rows), not their whole department."""
    async def _directory(token=None, manager_no=None, department=None, **kwargs):
        assert manager_no == "HOD1"
        assert department is None
        return {"entries": [], "last_synced_at": "unavailable"}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_team_directory", _directory)

    await tool_calling_tools.get_team_directory(caller=HOD, token="tok")


@pytest.mark.asyncio
async def test_executive_gets_company_wide_with_no_filters(monkeypatch):
    async def _directory(token=None, manager_no=None, department=None, **kwargs):
        assert manager_no is None
        assert department is None
        return {"entries": [{"employee_id": f"E{i}"} for i in range(50)], "last_synced_at": "unavailable"}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_team_directory", _directory)

    result = await tool_calling_tools.get_team_directory(caller=EXEC, token="tok")

    assert len(result["entries"]) == 50


@pytest.mark.asyncio
async def test_executive_count_employees_company_wide_and_any_department(monkeypatch):
    seen = []

    async def _count(token=None, manager_no=None, department=None, has_manager=None, **kwargs):
        seen.append((manager_no, department))
        return {"count": 339, "last_synced_at": "unavailable"}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "count_employees", _count)

    unscoped = await tool_calling_tools.count_employees(caller=EXEC, token="tok")
    scoped = await tool_calling_tools.count_employees(caller=EXEC, token="tok", department="Any Department At All")

    assert unscoped["count"] == 339
    assert scoped["count"] == 339
    assert seen == [(None, None), (None, "Any Department At All")]


@pytest.mark.asyncio
async def test_hod_count_employees_denied_for_a_different_department(monkeypatch):
    result = await tool_calling_tools.count_employees(caller=HOD, token="tok", department="Marketing")

    assert "error" in result
    assert "not authorized" in result["error"]


@pytest.mark.asyncio
async def test_hod_count_employees_denied_even_for_their_own_department(monkeypatch):
    """CHANGED 2026-09-16: unlike the different-department case above, this
    used to be ALLOWED (department scope covered the HOD's own department)
    -- now denied too, since HOD has no department scope at all anymore."""
    result = await tool_calling_tools.count_employees(caller=HOD, token="tok", department="Software Development")

    assert "error" in result
    assert "not authorized" in result["error"]