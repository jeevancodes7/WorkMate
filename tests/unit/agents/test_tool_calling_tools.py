"""Auth-wrapping tools for the tool-calling loop (agent.py's run_tool_calling_loop) -- tool_calling_tools.py."""
import pytest

from agentservice.app.agents.employee import tool_calling_tools
from security.keycloak_integration.authorization import EMPLOYEE_DATA_ALLOWED_FIELDS
from app.agents.shared import access

CALLER = {"employee_id": "WMI901", "role": "employee", "department": "Software Development"}


@pytest.mark.asyncio
async def test_get_employee_profile_strips_hc_fields_for_self(monkeypatch):
    """HC stripping is currently UNCONDITIONAL (self included) -- the manager's tool-calling prompt asks for a
    self-only exception, but that's an explicitly-held-open policy decision, not yet made."""
    async def _authorize(target, hierarchy, token):
        return {"allowed": True, "allowed_fields": None}

    async def _get_profile(employee_no, token=None):
        return {
            "profile": {
                "employee_id": "WMI901", "name": "Kavin D", "department": "Software Development",
                "salary": 999999, "personal_mobile": "9999999999",
            },
            "last_synced_at": "06 Aug 2026, 02:00 AM",
        }

    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_employee_profile", _get_profile)

    result = await tool_calling_tools.get_employee_profile("WMI901", caller=CALLER, token="tok")

    assert "salary" not in result["profile"]
    assert "personal_mobile" not in result["profile"]
    assert result["profile"]["name"] == "Kavin D"


@pytest.mark.asyncio
async def test_get_employee_profile_returns_the_newly_allow_listed_fields(monkeypatch):
    """official_email/ gender/birthday/manager_name/manager_email/skip_level_manager_id/ skip_level_manager_name
    are genuinely retrieved by employee_query. get_profile but used to be silently dropped here by the OLD,
    narrower."""
    async def _authorize(target, hierarchy, token):
        return {"allowed": True, "allowed_fields": sorted(EMPLOYEE_DATA_ALLOWED_FIELDS)}

    async def _get_profile(employee_no, token=None):
        return {
            "profile": {
                "employee_id": "WMI901", "name": "Kavin D", "department": "Software Development",
                "official_email": "kavin.d@example.com", "gender": "M", "birthday": "05-14",
                "manager_name": "Alice", "manager_email": "alice@example.com",
                "skip_level_manager_id": "WMI001", "skip_level_manager_name": "Bob",
            },
            "last_synced_at": None,
        }

    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_employee_profile", _get_profile)

    result = await tool_calling_tools.get_employee_profile("WMI901", caller=CALLER, token="tok")

    profile = result["profile"]
    assert profile["official_email"] == "kavin.d@example.com"
    assert profile["gender"] == "M"
    assert profile["birthday"] == "05-14"
    assert profile["manager_name"] == "Alice"
    assert profile["manager_email"] == "alice@example.com"
    assert profile["skip_level_manager_id"] == "WMI001"
    assert profile["skip_level_manager_name"] == "Bob"


@pytest.mark.asyncio
async def test_get_employee_profile_still_blocks_hc_fields_with_the_real_allow_list(monkeypatch):
    """Same real allow-list as the test above, but proving HC fields stay blocked regardless."""
    async def _authorize(target, hierarchy, token):
        return {"allowed": True, "allowed_fields": sorted(EMPLOYEE_DATA_ALLOWED_FIELDS)}

    async def _get_profile(employee_no, token=None):
        return {
            "profile": {
                "employee_id": "WMI901", "name": "Kavin D",
                "salary": 999999, "bank_account": "1234", "compensation": "secret",
            },
            "last_synced_at": None,
        }

    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_employee_profile", _get_profile)

    result = await tool_calling_tools.get_employee_profile("WMI901", caller=CALLER, token="tok")

    assert "salary" not in result["profile"]
    assert "bank_account" not in result["profile"]
    assert "compensation" not in result["profile"]


@pytest.mark.asyncio
async def test_self_only_fields_present_when_looking_up_own_profile(monkeypatch):
    """pf_esi/visa_details/family_members are not Highly Confidential, but
    are restricted to the caller's OWN record regardless of role -- present
    for self, stripped for anyone else (see the sibling test below)."""
    async def _authorize(target, hierarchy, token):
        return {"allowed": True, "allowed_fields": None}

    async def _get_profile(employee_no, token=None):
        return {
            "profile": {
                "employee_id": "WMI901", "name": "Kavin D",
                "pf_esi": {"uan": "123"}, "visa_details": [], "family_members": [{"name": "Spouse"}],
            },
            "last_synced_at": None,
        }

    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_employee_profile", _get_profile)

    result = await tool_calling_tools.get_employee_profile("WMI901", caller=CALLER, token="tok")

    assert result["profile"]["pf_esi"] == {"uan": "123"}
    assert result["profile"]["family_members"] == [{"name": "Spouse"}]


@pytest.mark.asyncio
async def test_self_only_fields_stripped_when_looking_up_someone_else(monkeypatch):
    """Same three fields, but the target is a DIFFERENT employee -- must be stripped even though the caller IS
    authorized to view this profile at all (e.g. an HR/executive role, or a manager viewing a direct report)."""
    async def _authorize(target, hierarchy, token):
        return {"allowed": True, "allowed_fields": None}  # authorized to view the profile in general

    async def _fetch_hierarchy_context(target, token):
        return {"target_department": "Software Development", "target_cost_centre": None, "manager_chain": []}

    async def _get_profile(employee_no, token=None):
        return {
            "profile": {
                "employee_id": "WMI999", "name": "Someone Else",
                "pf_esi": {"uan": "999"}, "visa_details": [{"country": "US"}], "family_members": [{"name": "Their Spouse"}],
            },
            "last_synced_at": None,
        }

    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(tool_calling_tools, "_fetch_hierarchy_context_or_raise", _fetch_hierarchy_context)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_employee_profile", _get_profile)

    result = await tool_calling_tools.get_employee_profile("WMI999", caller=CALLER, token="tok")

    assert "pf_esi" not in result["profile"]
    assert "visa_details" not in result["profile"]
    assert "family_members" not in result["profile"]
    assert result["profile"]["name"] == "Someone Else"


@pytest.mark.asyncio
async def test_get_employee_profile_denies_when_not_authorized(monkeypatch):
    async def _authorize(target, hierarchy, token):
        return {"allowed": False, "allowed_fields": None}

    async def _fetch_hierarchy_context(target, token):
        return None

    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(tool_calling_tools, "_fetch_hierarchy_context_or_raise", _fetch_hierarchy_context)

    result = await tool_calling_tools.get_employee_profile("WMI999", caller=CALLER, token="tok")

    assert "error" in result
    assert "not authorized" in result["error"]


@pytest.mark.asyncio
async def test_get_employee_profile_gives_retry_message_when_hierarchy_lookup_fails_transiently(monkeypatch):
    """The actual new behavior: a genuine RBAC denial (auth.allowed=False with hierarchy_context successfully
    resolved) still says "not authorized" -- but when the hierarchy lookup itself fails."""
    async def _authorize(target, hierarchy, token):
        # Mirrors is_target_in_scope()'s real fail-closed behavior when
        # hierarchy_context is None -- still denies, same as production.
        return {"allowed": False, "allowed_fields": None}

    async def _fetch_hierarchy_context_or_raise(target, token):
        raise tool_calling_tools.MCPServiceError("transient GreytHR failure")

    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(tool_calling_tools, "_fetch_hierarchy_context_or_raise", _fetch_hierarchy_context_or_raise)

    result = await tool_calling_tools.get_employee_profile("WMI999", caller=CALLER, token="tok")

    assert "error" in result
    assert "not authorized" not in result["error"]
    assert "try again" in result["error"]


@pytest.mark.asyncio
async def test_get_employee_profile_still_says_not_authorized_for_a_real_denial(monkeypatch):
    """Sibling of the test above -- confirms the retry message is specific
    to a verification failure, not a blanket change to every denial."""
    async def _authorize(target, hierarchy, token):
        return {"allowed": False, "allowed_fields": None}

    async def _fetch_hierarchy_context_or_raise(target, token):
        return {"target_department": "Sales", "target_cost_centre": None, "manager_chain": []}

    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(tool_calling_tools, "_fetch_hierarchy_context_or_raise", _fetch_hierarchy_context_or_raise)

    result = await tool_calling_tools.get_employee_profile("WMI999", caller=CALLER, token="tok")

    assert "not authorized" in result["error"]
    assert "try again" not in result["error"]


@pytest.mark.asyncio
async def test_search_employees_filters_out_rows_the_caller_is_not_authorized_to_see(monkeypatch):
    """Live regression 2026-08-27: an employee-role caller asking "show me the CEO's employee details" got a
    full row back via search_employees, which never checked authorization at all -- only get_employee_profile
    did."""
    async def _authorize(target, hierarchy, token):
        return {"allowed": target != "WMI699", "allowed_fields": None}

    async def _bulk_hierarchy_context(employee_nos, token=None):
        return {
            "results": {no: {"target_department": None, "target_cost_centre": None, "manager_chain": []}
                        for no in employee_nos},
            "last_synced_at": "06 Aug 2026, 02:00 AM",
        }

    async def _search(token=None, **filters):
        return {
            "results": [
                {"employee_id": "WMI901", "name": "Kavin D (self)"},
                {"employee_id": "WMI839", "name": "Bandi Vinay (authorized)"},
                {"employee_id": "WMI699", "name": "Bhaskara Narayana Prakash (CEO, not authorized)"},
            ],
            "last_synced_at": "06 Aug 2026, 02:00 AM",
        }

    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _bulk_hierarchy_context)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "search_employees", _search)

    result = await tool_calling_tools.search_employees(caller=CALLER, token="tok", name="a")

    ids = {row["employee_id"] for row in result["results"]}
    assert ids == {"WMI901", "WMI839"}
    assert "WMI699" not in ids
    assert result["denied_count"] == 1


@pytest.mark.asyncio
async def test_search_employees_denied_count_signals_exists_but_not_authorized(monkeypatch):
    """Live regression 2026-08-28: asking "show me the CEO's employee details" as an employee got "I couldn't
    find any employee named Bhaskara"."""
    async def _authorize(target, hierarchy, token):
        return {"allowed": False, "allowed_fields": None}

    async def _bulk_hierarchy_context(employee_nos, token=None):
        return {
            "results": {no: {"target_department": None, "target_cost_centre": None, "manager_chain": []}
                        for no in employee_nos},
            "last_synced_at": "unavailable",
        }

    async def _search(token=None, **filters):
        return {
            "results": [{"employee_id": "WMI699", "name": "Bhaskara Narayana Prakash"}],
            "last_synced_at": "unavailable",
        }

    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _bulk_hierarchy_context)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "search_employees", _search)

    result = await tool_calling_tools.search_employees(caller=CALLER, token="tok", name="Bhaskara")

    assert result["results"] == []
    assert result["denied_count"] == 1


@pytest.mark.asyncio
async def test_search_employees_denied_count_zero_when_genuinely_no_match(monkeypatch):
    """The opposite direction -- a search that legitimately matches nothing
    must still report denied_count == 0, so the model can correctly say
    "not found" rather than implying a hidden match exists."""
    async def _search(token=None, **filters):
        return {"results": [], "last_synced_at": "unavailable"}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "search_employees", _search)

    result = await tool_calling_tools.search_employees(caller=CALLER, token="tok", name="Nobody Real")

    assert result["results"] == []
    assert result["denied_count"] == 0


@pytest.mark.asyncio
async def test_search_employees_skips_per_row_auth_for_org_wide_roles(monkeypatch):
    """Live regression 2026-08-27: an HR-role caller asking a company-wide question triggered a real /authorize
    call PER matched row (up to 100), causing multi-minute TIMEOUTs."""
    calls = []

    async def _authorize(target, hierarchy, token):
        calls.append(target)
        return {"allowed": True, "allowed_fields": None}

    async def _search(token=None, **filters):
        return {
            "results": [{"employee_id": f"WMI{i}", "name": f"Person {i}"} for i in range(50)],
            "last_synced_at": "unavailable",
        }

    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "search_employees", _search)

    hr_caller = {"employee_id": "WMI522", "role": "hr", "department": None}
    result = await tool_calling_tools.search_employees(caller=hr_caller, token="tok")

    assert calls == []
    assert len(result["results"]) == 50


@pytest.mark.asyncio
async def test_search_employees_never_authorization_checks_self(monkeypatch):
    """Self should never need a round trip to /authorize -- same
    short-circuit convention as the other three tools."""
    calls = []

    async def _authorize(target, hierarchy, token):
        calls.append(target)
        return {"allowed": True, "allowed_fields": None}

    async def _search(token=None, **filters):
        return {"results": [{"employee_id": "WMI901", "name": "Kavin D"}], "last_synced_at": "unavailable"}

    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "search_employees", _search)

    result = await tool_calling_tools.search_employees(caller=CALLER, token="tok", name="Kavin")

    assert calls == []
    assert result["results"][0]["employee_id"] == "WMI901"


@pytest.mark.asyncio
async def test_search_employees_authorizes_non_self_rows_via_one_bulk_call_not_per_row(monkeypatch):
    """2026-09-11 fix for the N+1 authorization bug: confirmed live, a department-wide search's per-row
    authorization."""
    bulk_calls = []

    async def _bulk_hierarchy_context(employee_nos, token=None):
        bulk_calls.append(list(employee_nos))
        return {
            "results": {no: {"target_department": "Software Development", "target_cost_centre": None, "manager_chain": []}
                        for no in employee_nos},
            "last_synced_at": "unavailable",
        }

    async def _authorize(target, hierarchy, token):
        return {"allowed": True, "allowed_fields": None}

    async def _search(token=None, **filters):
        return {
            "results": [{"employee_id": f"WMI{i}", "name": f"Person {i}"} for i in range(30)],
            "last_synced_at": "unavailable",
        }

    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _bulk_hierarchy_context)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "search_employees", _search)

    result = await tool_calling_tools.search_employees(caller=CALLER, token="tok", department="Software Development")

    assert len(bulk_calls) == 1
    assert set(bulk_calls[0]) == {f"WMI{i}" for i in range(30)}
    assert len(result["results"]) == 30
    assert result["denied_count"] == 0


# fuzzy-matched rows must go through the SAME authorization/field. ---- filtering pipeline as any exact-matched
# row -- search_employees ---- ---- (this file) never sees HOW mcpservice found a row.

@pytest.mark.asyncio
async def test_search_employees_fuzzy_matched_row_denied_when_not_authorized(monkeypatch):
    """A caller who is NOT authorized for the fuzzy-resolved target must
    still be denied -- fuzzy matching narrows WHICH row mcpservice
    returns, it never widens who is allowed to see it."""
    async def _authorize(target, hierarchy, token):
        return {"allowed": False, "allowed_fields": None}

    async def _bulk_hierarchy_context(employee_nos, token=None):
        return {
            "results": {no: {"target_department": "HR", "target_cost_centre": None, "manager_chain": []}
                        for no in employee_nos},
            "last_synced_at": "unavailable",
        }

    async def _search(token=None, **filters):
        # Simulates employee_query.py's fuzzy fallback: query was "kavita
        # r", the row it actually resolved to is the real "Kavitha R".
        return {"results": [{"employee_id": "WMI913", "name": "Kavitha R"}], "last_synced_at": "unavailable"}

    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _bulk_hierarchy_context)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "search_employees", _search)

    result = await tool_calling_tools.search_employees(caller=CALLER, token="tok", name="kavita r")

    assert result["results"] == []
    assert result["denied_count"] == 1


@pytest.mark.asyncio
async def test_search_employees_fuzzy_matched_row_allowed_for_managers_direct_report(monkeypatch):
    """A manager authorized for the fuzzy-resolved target (their own
    direct report) must still see it -- same allow decision as an exact
    match would get."""
    manager_caller = {"employee_id": "WMI839", "role": "manager", "department": "Software Development"}

    async def _authorize(target, hierarchy, token):
        return {"allowed": "WMI839" in hierarchy.get("manager_chain", []), "allowed_fields": None}

    async def _bulk_hierarchy_context(employee_nos, token=None):
        return {
            "results": {no: {"target_department": "Software Development", "target_cost_centre": None,
                              "manager_chain": ["WMI839"]} for no in employee_nos},
            "last_synced_at": "unavailable",
        }

    async def _search(token=None, **filters):
        return {"results": [{"employee_id": "WMI913", "name": "Kavitha R"}], "last_synced_at": "unavailable"}

    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _bulk_hierarchy_context)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "search_employees", _search)

    result = await tool_calling_tools.search_employees(caller=manager_caller, token="tok", name="kavita r")

    assert [row["employee_id"] for row in result["results"]] == ["WMI913"]
    assert result["denied_count"] == 0


@pytest.mark.asyncio
async def test_search_employees_fuzzy_matched_row_hc_fields_still_stripped(monkeypatch):
    """Highly Confidential fields (salary/compensation/bank_account) must be stripped from a fuzzy-resolved row
    exactly as they would be from an exact-matched one."""
    async def _authorize(target, hierarchy, token):
        return {"allowed": True, "allowed_fields": None}

    async def _bulk_hierarchy_context(employee_nos, token=None):
        return {
            "results": {no: {"target_department": "HR", "target_cost_centre": None, "manager_chain": []}
                        for no in employee_nos},
            "last_synced_at": "unavailable",
        }

    async def _search(token=None, **filters):
        return {
            "results": [{
                "employee_id": "WMI913", "name": "Kavitha R",
                "personal_mobile": "9999999999", "salary": "95000",
            }],
            "last_synced_at": "unavailable",
        }

    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _bulk_hierarchy_context)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "search_employees", _search)

    result = await tool_calling_tools.search_employees(caller=CALLER, token="tok", name="kavita r")

    row = result["results"][0]
    assert row["personal_mobile"] == "9999999999"
    assert "salary" not in row
    assert row["name"] == "Kavitha R"


@pytest.mark.asyncio
async def test_search_employees_fuzzy_matched_row_hod_department_scope(monkeypatch):
    """HOD sees a fuzzy-resolved row within their own department, denied
    outside it -- same department-match rule as any exact match."""
    hod_caller = {"employee_id": "HOD1", "role": "hod", "department": "Software Development"}

    async def _authorize(target, hierarchy, token):
        return {"allowed": hierarchy.get("target_department") == "Software Development", "allowed_fields": None}

    async def _bulk_hierarchy_context(employee_nos, token=None):
        return {
            "results": {
                "WMI913": {"target_department": "Software Development", "target_cost_centre": None, "manager_chain": []},
                "WMI914": {"target_department": "Sales", "target_cost_centre": None, "manager_chain": []},
            },
            "last_synced_at": "unavailable",
        }

    async def _search(token=None, **filters):
        return {"results": [
            {"employee_id": "WMI913", "name": "Kavitha R"},
            {"employee_id": "WMI914", "name": "Kavitha Roy"},
        ], "last_synced_at": "unavailable"}

    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _bulk_hierarchy_context)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "search_employees", _search)

    result = await tool_calling_tools.search_employees(caller=hod_caller, token="tok", name="kavitha r")

    assert [row["employee_id"] for row in result["results"]] == ["WMI913"]
    assert result["denied_count"] == 1


@pytest.mark.asyncio
async def test_search_employees_fuzzy_matched_rows_hr_org_wide_no_per_row_check(monkeypatch):
    """HR/executive skip the per-row authorization round trip entirely,
    same as for any exact match -- fuzzy-resolved rows are no exception."""
    calls = []

    async def _authorize(target, hierarchy, token):
        calls.append(target)
        return {"allowed": True, "allowed_fields": None}

    async def _search(token=None, **filters):
        return {"results": [{"employee_id": "WMI913", "name": "Kavitha R"}], "last_synced_at": "unavailable"}

    hr_caller = {"employee_id": "WMI522", "role": "hr", "department": None}
    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "search_employees", _search)

    result = await tool_calling_tools.search_employees(caller=hr_caller, token="tok", name="kavita r")

    assert calls == []
    assert result["results"][0]["employee_id"] == "WMI913"


@pytest.mark.asyncio
async def test_get_team_directory_strips_hc_fields_from_every_row(monkeypatch):
    """Highest-risk case per the build spec -- HC stripping must apply per
    row in a directory/list result, not just to a single-profile shape."""
    async def _authorize(target, hierarchy, token):
        return {"allowed": True, "allowed_fields": None}

    async def _get_team_directory(token=None, manager_no=None, department=None, **kwargs):
        return {
            "entries": [
                {"employee_id": "WMI901", "name": "Kavin D", "salary": 100000},
                {"employee_id": "WMI902", "name": "Priya S", "salary": 200000, "personal_email": "priya@x.com"},
            ],
            "last_synced_at": "06 Aug 2026, 02:00 AM",
        }

    async def _fetch_hierarchy_context(target, token):
        return None

    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(tool_calling_tools, "_fetch_hierarchy_context_or_raise", _fetch_hierarchy_context)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_team_directory", _get_team_directory)

    result = await tool_calling_tools.get_team_directory(caller=CALLER, token="tok", manager_no="WMI839")

    for row in result["entries"]:
        assert "salary" not in row
    assert result["entries"][1]["personal_email"] == "priya@x.com"
    assert result["entries"][0]["name"] == "Kavin D"
    assert result["entries"][1]["name"] == "Priya S"


@pytest.mark.asyncio
async def test_get_team_directory_denies_department_outside_scope(monkeypatch):
    result = await tool_calling_tools.get_team_directory(
        caller={"employee_id": "WMI901", "role": "employee", "department": "Software Development"},
        token="tok", department="Sales",
    )
    assert "error" in result
    assert "not authorized" in result["error"]


@pytest.mark.asyncio
async def test_get_team_directory_org_wide_role_with_no_filters_means_company_wide(monkeypatch):
    """Same fix as count_employees -- they share _resolve_team_scope."""
    seen = {}

    async def _get_team_directory(token=None, manager_no=None, department=None, **kwargs):
        seen["manager_no"], seen["department"] = manager_no, department
        return {"entries": [], "last_synced_at": "unavailable"}

    hr_caller = {"employee_id": "WMI522", "role": "hr", "department": None}
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_team_directory", _get_team_directory)

    await tool_calling_tools.get_team_directory(caller=hr_caller, token="tok")

    assert seen["manager_no"] is None
    assert seen["department"] is None


@pytest.mark.asyncio
async def test_count_employees_returns_real_count(monkeypatch):
    async def _authorize(target, hierarchy, token):
        return {"allowed": True, "allowed_fields": None}

    async def _count(token=None, manager_no=None, department=None, has_manager=None, **kwargs):
        return {"count": 337, "last_synced_at": "06 Aug 2026, 02:00 AM"}

    hr_caller = {"employee_id": "WMI522", "role": "hr", "department": None}
    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "count_employees", _count)

    result = await tool_calling_tools.count_employees(caller=hr_caller, token="tok")

    assert result["count"] == 337


@pytest.mark.asyncio
async def test_count_employees_passes_through_has_manager_filter(monkeypatch):
    """Regression guard for the exact live failure (2026-08-27): "how many
    employees have no manager"."""
    seen = {}

    async def _count(token=None, manager_no=None, department=None, has_manager=None, **kwargs):
        seen["has_manager"] = has_manager
        return {"count": 1, "last_synced_at": "06 Aug 2026, 02:00 AM"}

    hr_caller = {"employee_id": "WMI522", "role": "hr", "department": None}
    monkeypatch.setattr(tool_calling_tools.raw_tools, "count_employees", _count)

    result = await tool_calling_tools.count_employees(caller=hr_caller, token="tok", has_manager=False)

    assert seen["has_manager"] is False
    assert result["count"] == 1


@pytest.mark.asyncio
async def test_count_employees_org_wide_role_with_no_filters_means_company_wide(monkeypatch):
    """Live regression 2026-08-27: an HR-role caller asking "how many employees are in the company" (no filters)
    got back THEIR OWN direct- report count (4) instead of the company-wide total."""
    seen = {}

    async def _count(token=None, manager_no=None, department=None, has_manager=None, **kwargs):
        seen["manager_no"], seen["department"] = manager_no, department
        return {"count": 337, "last_synced_at": "unavailable"}

    hr_caller = {"employee_id": "WMI522", "role": "hr", "department": None}
    monkeypatch.setattr(tool_calling_tools.raw_tools, "count_employees", _count)

    result = await tool_calling_tools.count_employees(caller=hr_caller, token="tok")

    assert seen["manager_no"] is None
    assert seen["department"] is None
    assert result["count"] == 337


@pytest.mark.asyncio
async def test_count_employees_non_org_wide_role_with_no_filters_defaults_to_own_team(monkeypatch):
    """The opposite direction of the regression above -- a non-org-wide
    role must still default to their own team, not company-wide, when no
    filter is named."""
    seen = {}

    async def _count(token=None, manager_no=None, department=None, has_manager=None, **kwargs):
        seen["manager_no"] = manager_no
        return {"count": 4, "last_synced_at": "unavailable"}

    manager_caller = {"employee_id": "WMI839", "role": "manager", "department": "Software Development"}
    monkeypatch.setattr(tool_calling_tools.raw_tools, "count_employees", _count)

    await tool_calling_tools.count_employees(caller=manager_caller, token="tok")

    assert seen["manager_no"] == "WMI839"


@pytest.mark.asyncio
async def test_count_employees_denies_department_outside_scope(monkeypatch):
    """Same scope rule as get_team_directory -- a count is the same
    underlying data sensitivity as the row list it's counting."""
    result = await tool_calling_tools.count_employees(
        caller={"employee_id": "WMI901", "role": "employee", "department": "Software Development"},
        token="tok", department="Sales",
    )
    assert "error" in result
    assert "not authorized" in result["error"]


def test_get_current_date_returns_iso_date():
    result = tool_calling_tools.get_current_date()
    assert len(result["today"]) == 10 and result["today"].count("-") == 2


@pytest.mark.asyncio
async def test_list_departments_allowed_for_hr(monkeypatch):
    async def _list_departments(token=None):
        return {
            "departments": [{"name": "Finance & Accounts", "headcount": 6}],
            "last_synced_at": "unavailable",
        }

    monkeypatch.setattr(tool_calling_tools.raw_tools, "list_departments", _list_departments)

    hr_caller = {"employee_id": "WMI522", "role": "hr", "department": None}
    result = await tool_calling_tools.list_departments(caller=hr_caller, token="tok")

    assert "error" not in result
    assert result["departments"] == [{"name": "Finance & Accounts", "headcount": 6}]


@pytest.mark.asyncio
async def test_list_departments_allowed_for_executive(monkeypatch):
    async def _list_departments(token=None):
        return {"departments": [], "last_synced_at": "unavailable"}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "list_departments", _list_departments)

    exec_caller = {"employee_id": "WMI699", "role": "executive", "department": "Executive Leadership"}
    result = await tool_calling_tools.list_departments(caller=exec_caller, token="tok")

    assert "error" not in result


@pytest.mark.asyncio
async def test_list_departments_denied_for_employee_manager_and_hod(monkeypatch):
    """Live regression 2026-08-28: this is company-wide structural data
    ("View Organization Data" in the RBAC matrix) -- only HR/executive
    should get it, same tier as an unscoped count_employees() call."""
    async def _list_departments(token=None):
        raise AssertionError("should never reach the raw tool for a denied role")

    monkeypatch.setattr(tool_calling_tools.raw_tools, "list_departments", _list_departments)

    for role in ("employee", "manager", "hod"):
        caller = {"employee_id": "E1", "role": role, "department": "Software Development"}
        result = await tool_calling_tools.list_departments(caller=caller, token="tok")
        assert "error" in result
        assert "not authorized" in result["error"]


@pytest.mark.asyncio
async def test_get_team_directory_passes_through_tenure_filters(monkeypatch):
    """Live regression 2026-08-28: "who has more than X years experience in
    this team/department" had no real tool support -- the model would have
    had to fetch every row and calculate() each person's tenure itself."""
    seen = {}

    async def _directory(token=None, manager_no=None, department=None, min_tenure_years=None, max_tenure_years=None):
        seen["min_tenure_years"] = min_tenure_years
        seen["max_tenure_years"] = max_tenure_years
        return {"entries": [{"employee_id": "E1", "name": "Veteran"}], "last_synced_at": "unavailable"}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_team_directory", _directory)

    # No manager_no/department passed -- resolves to the caller's own team via _resolve_team_scope's "no scope
    # named" default, which skips _authorize() entirely (unlike an explicit manager_no, which always calls it,
    # even for self).
    result = await tool_calling_tools.get_team_directory(
        caller=CALLER, token="tok", min_tenure_years=3.0,
    )

    assert seen["min_tenure_years"] == 3.0
    assert seen["max_tenure_years"] is None
    assert result["entries"][0]["name"] == "Veteran"


@pytest.mark.asyncio
async def test_count_employees_passes_through_tenure_filters(monkeypatch):
    seen = {}

    async def _count(token=None, manager_no=None, department=None, has_manager=None,
                      min_tenure_years=None, max_tenure_years=None):
        seen["min_tenure_years"] = min_tenure_years
        seen["max_tenure_years"] = max_tenure_years
        return {"count": 4, "last_synced_at": "unavailable"}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "count_employees", _count)

    # No manager_no/department passed -- same "no scope named" default as
    # the get_team_directory test above, skips _authorize() entirely.
    result = await tool_calling_tools.count_employees(
        caller=CALLER, token="tok", max_tenure_years=1.0,
    )

    assert seen["min_tenure_years"] is None
    assert seen["max_tenure_years"] == 1.0
    assert result["count"] == 4


@pytest.mark.asyncio
async def test_employee_role_self_hierarchy_is_restricted_to_four_people(monkeypatch):
    """Employee-role self-lookup gets ONLY manager/hod/ceo/founder name+id -- never the raw
    manager_chain_entries/direct_reports rows."""
    async def _get_hierarchy(employee_no, token=None):
        return {
            "direct_reports": [],
            "manager_chain_entries": [
                {"employee_id": "WMI464", "name": "Sandeep Venkatesh Gowda", "designation": "", "manager_id": None},
                {"employee_id": "WMI699", "name": "Bhaskara Narayana Prakash", "designation": "", "manager_id": None},
                {"employee_id": "WMUS0001", "name": "C S Rao", "designation": "", "manager_id": None},
            ],
            "last_synced_at": None,
        }

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_reporting_hierarchy", _get_hierarchy)
    monkeypatch.setitem(tool_calling_tools.DEPARTMENT_HOD_MAP, "Software Development",
                         {"employee_id": "WMI062", "name": "Mohan K R"})

    result = await tool_calling_tools.get_reporting_hierarchy("WMI901", caller=CALLER, token="tok")

    assert result == {
        "manager": {"employee_id": "WMI464", "name": "Sandeep Venkatesh Gowda"},
        "hod": {"employee_id": "WMI062", "name": "Mohan K R"},
        "ceo": tool_calling_tools.CEO,
        "founder": tool_calling_tools.FOUNDER,
    }


@pytest.mark.asyncio
async def test_employee_role_self_hierarchy_hod_none_when_department_unmapped(monkeypatch):
    """A department with no DEPARTMENT_HOD_MAP entry comes back with
    hod: None -- never a guess, and never an error."""
    async def _get_hierarchy(employee_no, token=None):
        return {
            "direct_reports": [],
            "manager_chain_entries": [
                {"employee_id": "WMI464", "name": "Sandeep Venkatesh Gowda", "designation": "", "manager_id": None},
            ],
            "last_synced_at": None,
        }

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_reporting_hierarchy", _get_hierarchy)
    monkeypatch.delitem(tool_calling_tools.DEPARTMENT_HOD_MAP, "Software Development")

    result = await tool_calling_tools.get_reporting_hierarchy("WMI901", caller=CALLER, token="tok")

    assert result["hod"] is None
    assert result["manager"] == {"employee_id": "WMI464", "name": "Sandeep Venkatesh Gowda"}


@pytest.mark.asyncio
async def test_manager_role_self_hierarchy_is_not_restricted(monkeypatch):
    """The narrowing is Employee-role-only -- a Manager/HOD/HR/Executive
    caller looking up their own hierarchy still gets the full
    manager_chain_entries/direct_reports shape, unchanged."""
    manager_caller = {"employee_id": "WMI464", "role": "manager", "department": "Project Management"}

    async def _get_hierarchy(employee_no, token=None):
        return {
            "direct_reports": [{"employee_id": "WMI690", "name": "Nitin V"}],
            "manager_chain_entries": [{"employee_id": "WMI699", "name": "Bhaskara Narayana Prakash"}],
            "last_synced_at": "06 Aug 2026, 02:00 AM",
        }

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_reporting_hierarchy", _get_hierarchy)

    result = await tool_calling_tools.get_reporting_hierarchy("WMI464", caller=manager_caller, token="tok")

    assert result["direct_reports"] == [{"employee_id": "WMI690", "name": "Nitin V"}]
    assert "manager" not in result


@pytest.mark.asyncio
async def test_get_management_status_authorizes_via_one_bulk_call_not_per_target(monkeypatch):
    """New 2026-09-11 bulk tool: for "list managers in my department", the model calls
    search_employees(department=X) then this ONCE with all matched employee_nos."""
    bulk_calls = []
    status_calls = []

    async def _bulk_hierarchy_context(employee_nos, token=None):
        bulk_calls.append(list(employee_nos))
        return {
            "results": {no: {"target_department": "Software Development", "target_cost_centre": None, "manager_chain": []}
                        for no in employee_nos},
            "last_synced_at": "unavailable",
        }

    async def _authorize(target, hierarchy, token):
        return {"allowed": True, "allowed_fields": None}

    async def _get_management_status(employee_nos, token=None):
        status_calls.append(list(employee_nos))
        return {
            "results": {no: {"is_manager": no == "WMI5", "direct_report_count": 3 if no == "WMI5" else 0} for no in employee_nos},
            "last_synced_at": None,
        }

    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _bulk_hierarchy_context)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_management_status", _get_management_status)

    employee_nos = [f"WMI{i}" for i in range(30)]
    result = await tool_calling_tools.get_management_status(employee_nos, caller=CALLER, token="tok")

    assert len(bulk_calls) == 1
    assert len(status_calls) == 1
    assert set(bulk_calls[0]) == set(status_calls[0]) == set(employee_nos)
    assert result["denied_count"] == 0
    assert result["results"]["WMI5"]["is_manager"] is True


@pytest.mark.asyncio
async def test_get_management_status_denies_unauthorized_targets(monkeypatch):
    """A target the bulk auth check denies is dropped from `results` and
    counted in `denied_count`, same contract as search_employees -- never
    silently omitted with no signal that a real employee was withheld."""
    async def _bulk_hierarchy_context(employee_nos, token=None):
        return {
            "results": {no: {"target_department": "Other Dept", "target_cost_centre": None, "manager_chain": []}
                        for no in employee_nos},
            "last_synced_at": "unavailable",
        }

    async def _authorize(target, hierarchy, token):
        return {"allowed": target == "WMI1", "allowed_fields": None}

    async def _get_management_status(employee_nos, token=None):
        return {"results": {no: {"is_manager": False, "direct_report_count": 0} for no in employee_nos}, "last_synced_at": None}

    monkeypatch.setattr(access, "authorize", _authorize)
    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _bulk_hierarchy_context)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_management_status", _get_management_status)

    result = await tool_calling_tools.get_management_status(["WMI1", "WMI2"], caller=CALLER, token="tok")

    assert result["denied_count"] == 1
    assert "WMI2" not in result["results"]
    assert "WMI1" in result["results"]


@pytest.mark.asyncio
async def test_get_management_status_never_authorization_checks_self(monkeypatch):
    """The caller's own employee_no is always included without a bulk-auth
    round trip, same self short-circuit as search_employees."""
    bulk_calls = []

    async def _bulk_hierarchy_context(employee_nos, token=None):
        bulk_calls.append(list(employee_nos))
        return {"results": {}, "last_synced_at": "unavailable"}

    async def _get_management_status(employee_nos, token=None):
        return {"results": {no: {"is_manager": False, "direct_report_count": 0} for no in employee_nos}, "last_synced_at": None}

    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _bulk_hierarchy_context)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_management_status", _get_management_status)

    result = await tool_calling_tools.get_management_status([CALLER["employee_id"]], caller=CALLER, token="tok")

    # _authorize_targets_bulk short-circuits on an empty non-self target
    # list before ever calling get_bulk_hierarchy_context.
    assert bulk_calls == []
    assert result["denied_count"] == 0
    assert CALLER["employee_id"] in result["results"]


@pytest.mark.asyncio
async def test_get_management_status_org_wide_role_skips_bulk_auth_entirely(monkeypatch):
    """HR/executive roles skip the bulk hierarchy round trip entirely --
    is_target_in_scope() always allows those roles anyway, same
    _ORG_WIDE_ROLES short-circuit as search_employees."""
    hr_caller = {"employee_id": "WMI001", "role": "hr", "department": "HR"}
    bulk_calls = []

    async def _bulk_hierarchy_context(employee_nos, token=None):
        bulk_calls.append(list(employee_nos))
        return {"results": {}, "last_synced_at": "unavailable"}

    async def _get_management_status(employee_nos, token=None):
        return {"results": {no: {"is_manager": False, "direct_report_count": 0} for no in employee_nos}, "last_synced_at": None}

    monkeypatch.setattr(access, "get_bulk_hierarchy_context", _bulk_hierarchy_context)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_management_status", _get_management_status)

    result = await tool_calling_tools.get_management_status(["WMI2", "WMI3"], caller=hr_caller, token="tok")

    assert bulk_calls == []
    assert result["denied_count"] == 0
    assert set(result["results"]) == {"WMI2", "WMI3"}


@pytest.mark.asyncio
async def test_get_management_status_empty_input_returns_cleanly(monkeypatch):
    result = await tool_calling_tools.get_management_status([], caller=CALLER, token="tok")
    assert result == {"results": {}, "denied_count": 0, "last_synced_at": None}


@pytest.mark.asyncio
async def test_get_direct_report_management_status_answers_in_one_call(monkeypatch):
    """Live regression 2026-09-10: "how many of my direct reports are managers" made the tool-calling loop check
    each report individually (one call per person), hitting MAX_TOOL_CALL_ITERATIONS for a 19-person team."""
    hod_caller = {"employee_id": "WMI464", "role": "hod", "department": "Project Management"}
    calls = {"hierarchy": 0, "management_status": 0}

    async def _get_hierarchy(employee_no, token=None):
        calls["hierarchy"] += 1
        return {
            "direct_reports": [
                {"employee_id": "WMI257", "name": "Jaaswanth CH"},
                {"employee_id": "WMI690", "name": "Nitin V"},
            ],
            "last_synced_at": None,
        }

    async def _get_management_status(employee_nos, token=None):
        calls["management_status"] += 1
        return {
            "results": {
                "WMI257": {"is_manager": True, "direct_report_count": 4},
                "WMI690": {"is_manager": False, "direct_report_count": 0},
            },
            "last_synced_at": None,
        }

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_reporting_hierarchy", _get_hierarchy)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_management_status", _get_management_status)

    result = await tool_calling_tools.get_direct_report_management_status(caller=hod_caller, token="tok")

    assert calls == {"hierarchy": 1, "management_status": 1}
    assert result["manager_count"] == 1
    assert result["total_direct_reports"] == 2
    assert {"employee_id": "WMI257", "name": "Jaaswanth CH", "is_manager": True, "direct_report_count": 4} in result["entries"]


@pytest.mark.asyncio
async def test_get_direct_report_management_status_empty_for_no_reports(monkeypatch):
    """Employee-role self-lookup never includes direct_reports at all (see
    _employee_self_hierarchy_view) -- must come back as a clean zero
    result, never an error."""
    employee_caller = {"employee_id": "WMI901", "role": "employee", "department": "Software Development"}

    async def _get_hierarchy(employee_no, token=None):
        return {"manager": {"employee_id": "WMI464", "name": "Sandeep Venkatesh Gowda"}}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_reporting_hierarchy", _get_hierarchy)

    result = await tool_calling_tools.get_direct_report_management_status(caller=employee_caller, token="tok")

    assert result == {"entries": [], "manager_count": 0, "total_direct_reports": 0, "last_synced_at": None}