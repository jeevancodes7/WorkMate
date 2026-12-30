"""Employee Information Agent -- tool-SELECTION correctness audit."""
import json

import httpx
import pytest

from app.agents.employee import agent as employee_agent
from app.agents.employee import graph as employee_graph
from app.agents.shared import tool_loop
from app.agents.employee import prompts as employee_prompts
from app.agents.employee import tool_calling_tools

CALLER_EMPLOYEE = {"employee_id": "WMI901", "role": "employee", "department": "Software Development"}
CALLER_MANAGER = {"employee_id": "WMI500", "role": "manager", "department": "Engineering"}
CALLER_HR = {"employee_id": "WMI001", "role": "hr", "department": "Human Resources"}
CALLER_EXECUTIVE = {"employee_id": "WMI699", "role": "executive", "department": "Executive Leadership"}
CALLER_HOD = {"employee_id": "WMI700", "role": "hod", "department": "Engineering"}


# =====================================================================
# PART 1 -- static schema/prompt consistency (deterministic, no LLM)
# =====================================================================

def _schema_names() -> set[str]:
    return {t["function"]["name"] for t in employee_agent._TOOL_SCHEMAS}


def _schema_by_name(name: str) -> dict:
    return next(t for t in employee_agent._TOOL_SCHEMAS if t["function"]["name"] == name)


def _dispatch_names() -> set[str]:
    return set(employee_agent._build_tool_functions().keys())


def test_every_schema_tool_is_wired_to_a_dispatchable_function():
    missing = _schema_names() - _dispatch_names()
    assert not missing, f"Tools in _TOOL_SCHEMAS with no dispatch function: {missing}"


def test_every_dispatchable_function_has_a_schema():
    """A dispatchable tool with no schema can never be selected by the LLM at
    all -- dead code at best, a latent bug if something still expects it to
    be reachable."""
    extra = _dispatch_names() - _schema_names()
    assert not extra, f"Dispatchable tools with no _TOOL_SCHEMAS entry (unselectable by the LLM): {extra}"


def test_every_schema_tool_is_documented_in_the_system_prompt():
    """Regression guard for the gap this audit found and fixed."""
    prompt = employee_prompts.build_tool_calling_messages({}, [])[0]["content"]
    missing = {name for name in _schema_names() if name not in prompt}
    assert not missing, f"Tools missing from the system prompt's TOOLS section: {missing}"


def test_get_direct_report_management_status_takes_no_target_argument():
    """Structural guard: this tool's whole contract is "the caller's OWN direct reports" -- it must never grow
    an employee_no-shaped parameter, since that's precisely what stops an LLM from being able to."""
    schema = _schema_by_name("get_direct_report_management_status")
    assert schema["function"]["parameters"]["properties"] == {}


@pytest.mark.parametrize("name", ["get_employee_profile", "get_reporting_hierarchy"])
def test_single_employee_tools_require_employee_no(name):
    schema = _schema_by_name(name)
    assert schema["function"]["parameters"]["required"] == ["employee_no"]


def test_calculate_requires_expression():
    assert _schema_by_name("calculate")["function"]["parameters"]["required"] == ["expression"]


def test_scope_section_carves_out_standalone_arithmetic_and_date_requests():
    """Regression guard for a live-LLM-confirmed bug: the SCOPE section's original two-category definition."""
    prompt = employee_prompts.EMPLOYEE_AGENT_TOOL_CALLING_SYSTEM_PROMPT.lower()
    assert "in scope" in prompt
    assert "even asked completely on their own" in prompt
    assert "no hr entity named" in prompt


def test_get_management_status_documents_single_employee_usage():
    """Regression guard for a live-LLM-confirmed bug: "Is E123 a manager?" selected get_employee_profile instead
    of get_management_status -- get_management_status's original description only framed it around a LIST."""
    profile_description = _schema_by_name("get_employee_profile")["function"]["description"]
    mgmt_status_description = _schema_by_name("get_management_status")["function"]["description"]
    assert "get_management_status" in profile_description
    assert "one" in mgmt_status_description.lower() and "employee" in mgmt_status_description.lower()
    assert "is e123 a manager" in mgmt_status_description.lower()


def test_prompt_forbids_defaulting_a_third_person_pronoun_to_the_caller():
    """Regression guard for a live-LLM-confirmed bug."""
    prompt = employee_prompts.EMPLOYEE_AGENT_TOOL_CALLING_SYSTEM_PROMPT.lower()
    assert "silently substitute the requester's own employee_id" in prompt
    assert "are the only words that mean the requester" in prompt


def test_prompt_distinguishes_temporarily_unavailable_from_not_authorized():
    """Confirmed live 2026-09-13: count_employees's genuine "employee count is currently unavailable" error."""
    prompt = employee_prompts.EMPLOYEE_AGENT_TOOL_CALLING_SYSTEM_PROMPT.lower()
    assert "temporarily unavailable" in prompt
    assert "no authorization check" in prompt


def test_count_employees_unavailable_error_never_says_not_authorized():
    """The tool's own error text for an MCPServiceError must never contain "not authorized" wording -- that
    phrase is reserved for genuine RBAC denials (see _NOT_AUTHORIZED_MESSAGE/_denial_message), so the prompt's
    lexical distinction."""
    assert "not authorized" not in tool_calling_tools._COULD_NOT_VERIFY_MESSAGE


def test_search_employees_documents_the_get_employee_profile_handoff():
    """The audit fix: search_employees's row is a fixed, limited shape."""
    description = _schema_by_name("search_employees")["function"]["description"]
    assert "get_employee_profile" in description


# PART 2 -- canonical intent -> expected tool matrix.

INTENT_TOOL_MATRIX = [
    ("A: single employee (attribute)", "What is E123's designation?", "get_employee_profile", "single employee's profile"),
    ("A: single employee (profile)", "Give me the profile of E123.", "get_employee_profile", "single employee's profile"),
    ("B: department search", "Who works in Engineering?", "search_employees", "Find employees matching"),
    ("B: designation search", "Who are the Senior Developers?", "search_employees", "Find employees matching"),
    ("B: name search", "Find employees matching Kavin.", "search_employees", "name-only lookup"),
    ("C: count", "How many employees are in Engineering?", "count_employees", "instead of search_employees"),
    ("D: average tenure (scoped)", "What is the average tenure in Engineering?", "get_average_tenure", "instead of fetching every matching employee"),
    ("D: average tenure (cross-department)", "Which department has the highest average tenure?", "get_department_average_tenure", "never call get_average_tenure once per department"),
    ("E: tenure distribution (scoped)", "Show the tenure distribution for Engineering.", "get_tenure_distribution", "instead of calling count_employees once per range"),
    ("E: tenure distribution (cross-department)", "Department-wise counts by years of experience.", "get_department_tenure_distribution", "never call get_tenure_distribution once per department"),
    ("F: manager lookup", "Who is E123's manager?", "get_reporting_hierarchy", "who this employee reports to"),
    ("F: direct reports of a named employee", "Who reports to E123?", "get_reporting_hierarchy", "who reports to them"),
    ("G: management status of a group", "Who are the managers in Engineering?", "get_management_status", "themselves a manager"),
    ("H: caller's own direct-report status", "Which of my direct reports are managers?", "get_direct_report_management_status", "the caller's own direct reports"),
    ("I: team directory", "Show my team.", "get_team_directory", "full list of employees under a manager"),
    ("J: single-department gender", "What's the gender distribution in Engineering?", "get_team_directory", "for a single department's gender"),
    ("J: cross-department gender", "Compare gender distribution across departments.", "get_department_gender_distribution", "spanning more than one department"),
    ("K: department list", "List all departments.", "list_departments", "only way to answer"),
    ("K: company-wide managers", "List out all the managers in this company.", "list_managers", "every active employee, company-wide"),
    ("F: my direct reports", "Who reports to me?", "get_reporting_hierarchy", "who reports to me"),
    ("L: date", "What is today's date?", "get_current_date", "always call this for"),
    ("L: calculation", "Calculate 25% of 800.", "calculate", "percentage(part, whole)"),
    ("L: calculation, decontextualized-but-HR-adjacent", "Calculate 10% of 500 employees.", "calculate", "asked completely on their own"),
    ("N: combined filters (count)", "How many Senior Developers are in Engineering?", "count_employees", "instead of search_employees"),
    ("O: org-wide count", "How many employees are there?", "count_employees", "company-wide"),
]


@pytest.mark.parametrize("category, request_text, expected_tool, evidence", INTENT_TOOL_MATRIX)
def test_expected_tool_is_documented_for_the_scenario(category, request_text, expected_tool, evidence):
    schema_description = _schema_by_name(expected_tool)["function"]["description"]
    haystack = (schema_description + " " + employee_prompts.EMPLOYEE_AGENT_TOOL_CALLING_SYSTEM_PROMPT).lower()
    assert evidence.lower() in haystack, (
        f"{category}: expected {expected_tool!r} to be the documented tool for {request_text!r}, "
        f"but {evidence!r} isn't present in its schema description or the system prompt"
    )


# get_management_status over-triggering fix.

NEGATIVE_TOOL_MATRIX = [
    ("P: department listing (not a manager question)", "List employees in Engineering.", "get_team_directory", "do not automatically"),
    ("Q: department headcount (not a manager question)", "How many employees are in Engineering?", "count_employees", "instead of search_employees"),
]


@pytest.mark.parametrize("category, request_text, expected_tool, evidence", NEGATIVE_TOOL_MATRIX)
def test_non_manager_scenarios_do_not_point_at_management_status(category, request_text, expected_tool, evidence):
    """The expected tool for a plain listing/headcount question is
    documented (schema description or system prompt, same combined-haystack
    convention as test_expected_tool_is_documented_for_the_scenario above)
    WITHOUT nudging toward get_management_status -- proves the "don't
    automatically chain" guidance actually exists, not just get_management_
    status's own description."""
    schema_description = _schema_by_name(expected_tool)["function"]["description"]
    haystack = (schema_description + " " + employee_prompts.EMPLOYEE_AGENT_TOOL_CALLING_SYSTEM_PROMPT).lower()
    assert evidence.lower() in haystack, (
        f"{category}: expected guidance {evidence!r} for {request_text!r} not found in "
        f"{expected_tool!r}'s schema description or the system prompt"
    )


def test_get_management_status_schema_restricts_itself_to_genuine_manager_questions():
    """The get_management_status tool's OWN guidance (schema description or
    system prompt) must explicitly warn against speculative/automatic
    invocation -- the primary fix for the live regression."""
    description = _schema_by_name("get_management_status")["function"]["description"]
    lowered = (description + " " + employee_prompts.EMPLOYEE_AGENT_TOOL_CALLING_SYSTEM_PROMPT).lower()
    assert "only call this when" in lowered
    assert "never speculatively" in lowered or "never automatically" in lowered


def test_get_team_directory_schema_warns_against_auto_chaining_management_status():
    description = _schema_by_name("get_team_directory")["function"]["description"]
    haystack = (description + " " + employee_prompts.EMPLOYEE_AGENT_TOOL_CALLING_SYSTEM_PROMPT).lower()
    assert "do not automatically" in haystack
    assert "get_management_status" in haystack


def test_leave_agent_has_no_management_status_tool():
    """Structural guarantee: the Leave agent's own tool schema never
    includes get_management_status at all -- "department leave" can never
    trigger it, by construction, regardless of prompt wording."""
    from app.agents.leave import agent as leave_agent
    names = {t["function"]["name"] for t in leave_agent._TOOL_SCHEMAS}
    assert "get_management_status" not in names


def test_attendance_agent_has_no_management_status_tool():
    """Same structural guarantee for the Attendance agent -- "department
    attendance" can never trigger get_management_status, by construction."""
    from app.agents.attendance import agent as attendance_agent
    names = {t["function"]["name"] for t in attendance_agent._TOOL_SCHEMAS}
    assert "get_management_status" not in names


def test_genuine_manager_question_still_resolves_to_management_status():
    """Regression guard for the opposite direction -- the new restriction
    must not accidentally remove get_management_status's own documented
    applicability for a genuine "who are the managers" question."""
    schema_description = _schema_by_name("get_management_status")["function"]["description"]
    assert "themselves a manager" in schema_description.lower()


# PART 3 -- end-to-end dispatch/argument/authorization correctness Drives the REAL graph.

def _install_transport(monkeypatch, handler) -> None:
    transport = httpx.MockTransport(handler)
    real_async_client = httpx.AsyncClient

    def _client_with_mock_transport(*args, **kwargs):
        kwargs["transport"] = transport
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", _client_with_mock_transport)


def _completion_response(*, content=None, tool_calls=None) -> httpx.Response:
    message = {"role": "assistant", "content": content, "tool_calls": tool_calls}
    return httpx.Response(200, json={"choices": [{"message": message}]})


@pytest.fixture(autouse=True)
def _reset_shared_http_client():
    employee_graph.AGENT._http_client = None
    tool_loop.llm_circuit_breaker.reset()
    yield
    employee_graph.AGENT._http_client = None
    tool_loop.llm_circuit_breaker.reset()


async def _run_scripted_turn(monkeypatch, *, caller, user_message: str, tool_call_script: list[tuple[str, dict]]):
    """Scripts THINK's first call to return exactly `tool_call_script` as tool_calls, and its second call (after
    observe_result folds the tool results back in) to return a plain content-only completion, ending the loop."""
    monkeypatch.setattr(
        employee_graph.AGENT, "get_toolcalling_llm_config",
        lambda model_override=None: {"base_url": "http://llm.test", "api_key": "test-key", "model": model_override or "cerebro-llm"},
    )
    calls_made = {"n": 0}

    def _handler(request: httpx.Request) -> httpx.Response:
        calls_made["n"] += 1
        if calls_made["n"] == 1:
            tool_calls = [
                {"id": f"call_{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
                for i, (name, args) in enumerate(tool_call_script)
            ]
            return _completion_response(content=None, tool_calls=tool_calls)
        return _completion_response(content="Here is your answer.", tool_calls=None)

    _install_transport(monkeypatch, _handler)

    return await employee_graph.run_employee_agent_graph(
        caller, [{"role": "user", "content": user_message}], "test-token",
    )


@pytest.mark.asyncio
async def test_self_lookup_get_employee_profile_passes_exact_employee_no_through(monkeypatch):
    """A: single employee."""
    captured = {}

    async def _fake_get_profile(employee_no, token=None):
        captured["employee_no"] = employee_no
        return {"profile": {"employee_id": employee_no, "name": "Kavin D", "department": "Software Development"}, "last_synced_at": None}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_employee_profile", _fake_get_profile)

    answer, tool_results = await _run_scripted_turn(
        monkeypatch, caller=CALLER_EMPLOYEE, user_message="What is my designation?",
        tool_call_script=[("get_employee_profile", {"employee_no": "WMI901"})],
    )

    assert captured["employee_no"] == "WMI901"
    assert tool_results[0]["tool"] == "get_employee_profile"
    assert tool_results[0]["result"]["profile"]["name"] == "Kavin D"
    assert answer == "Here is your answer."


@pytest.mark.asyncio
async def test_manager_role_department_scope_request_is_denied_not_bypassed(monkeypatch):
    """Section 14 -- tool selection must never become an authorization bypass."""
    called = {"n": 0}

    async def _fake_get_team_directory(**kwargs):
        called["n"] += 1
        return {"entries": [], "last_synced_at": None}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_team_directory", _fake_get_team_directory)

    answer, tool_results = await _run_scripted_turn(
        monkeypatch, caller=CALLER_MANAGER, user_message="Show me everyone in Engineering.",
        tool_call_script=[("get_team_directory", {"department": "Engineering"})],
    )

    assert called["n"] == 0  # raw GreytHR-backed tool never reached
    assert "error" in tool_results[0]["result"]
    assert "not authorized" in tool_results[0]["result"]["error"]


@pytest.mark.asyncio
async def test_hr_role_department_scope_passes_through_exact_department_unmodified(monkeypatch):
    """Section 12 -- argument correctness. An authorized (HR) caller's named
    department must reach raw_tools EXACTLY as given -- never silently
    widened to org-wide, never narrowed/substituted to something else."""
    captured = {}

    async def _fake_get_team_directory(**kwargs):
        captured.update(kwargs)
        return {"entries": [], "last_synced_at": None}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_team_directory", _fake_get_team_directory)

    await _run_scripted_turn(
        monkeypatch, caller=CALLER_HR, user_message="Show everyone in Engineering.",
        tool_call_script=[("get_team_directory", {"department": "Engineering"})],
    )

    assert captured["department"] == "Engineering"
    assert captured["manager_no"] is None


@pytest.mark.asyncio
async def test_count_employees_department_argument_is_not_fabricated_when_unspecified(monkeypatch):
    """Section 12 -- unspecified arguments must remain unset/default, never fabricated."""
    captured = {}

    async def _fake_count(**kwargs):
        captured.update(kwargs)
        return {"count": 42, "last_synced_at": None}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "count_employees", _fake_count)

    await _run_scripted_turn(
        monkeypatch, caller=CALLER_HR, user_message="How many employees are there?",
        tool_call_script=[("count_employees", {})],
    )

    assert captured["department"] is None
    assert captured["manager_no"] is None


@pytest.mark.asyncio
async def test_get_direct_report_management_status_ignores_a_fabricated_target_argument(monkeypatch):
    """Structural robustness: this tool's dispatch signature has no employee_no-shaped parameter (see the PART 1
    schema guard above) -- proving that even if a malformed/fabricated tool_call tried to smuggle one in,
    dispatch fails closed."""
    async def _fake_get_hierarchy(employee_no, token=None):
        return {"direct_reports": [], "manager_chain": [], "manager_chain_entries": [], "last_synced_at": None}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_reporting_hierarchy", _fake_get_hierarchy)

    answer, tool_results = await _run_scripted_turn(
        monkeypatch, caller=CALLER_EMPLOYEE, user_message="Which of E123's direct reports are managers?",
        tool_call_script=[("get_direct_report_management_status", {"employee_no": "E123"})],
    )

    assert "error" in tool_results[0]["result"]  # fabricated arg -> TypeError -> caught, not silently ignored
    assert answer == "Here is your answer."


# =====================================================================
# Regression tests for the 2026-09-13 live CEO-query trace findings.
# =====================================================================

@pytest.mark.asyncio
async def test_executive_get_employee_profile_for_another_employee_skips_hierarchy_fetch(monkeypatch):
    """Confirmed live 2026-09-13: an executive's "show employee profile of Kavin D" resolved the name via
    search_employees correctly, then FAILED TWICE on get_employee_profile(employee_no="WMI901") with "I couldn't
    verify this right."""
    hierarchy_fetch_called = {"n": 0}

    async def _fake_fetch_hierarchy_context_or_raise(target, token):
        hierarchy_fetch_called["n"] += 1
        return {"target_department": "Software Development", "target_cost_centre": None, "manager_chain": []}

    async def _fake_get_profile(employee_no, token=None):
        return {"profile": {"employee_id": employee_no, "name": "Kavin D"}, "last_synced_at": None}

    monkeypatch.setattr(tool_calling_tools, "_fetch_hierarchy_context_or_raise", _fake_fetch_hierarchy_context_or_raise)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_employee_profile", _fake_get_profile)

    answer, tool_results = await _run_scripted_turn(
        monkeypatch, caller=CALLER_EXECUTIVE, user_message="Show me the employee profile of Kavin D.",
        tool_call_script=[("get_employee_profile", {"employee_no": "WMI901"})],
    )

    assert hierarchy_fetch_called["n"] == 0
    assert tool_results[0]["result"]["profile"]["name"] == "Kavin D"
    assert answer == "Here is your answer."


@pytest.mark.asyncio
async def test_hr_get_employee_profile_for_another_employee_also_skips_hierarchy_fetch(monkeypatch):
    """Same fix as above, for the HR role -- both _ORG_WIDE_ROLES members
    must be covered, not just executive."""
    hierarchy_fetch_called = {"n": 0}

    async def _fake_fetch_hierarchy_context_or_raise(target, token):
        hierarchy_fetch_called["n"] += 1
        return {"target_department": "Engineering", "target_cost_centre": None, "manager_chain": []}

    async def _fake_get_profile(employee_no, token=None):
        return {"profile": {"employee_id": employee_no, "name": "Someone Else"}, "last_synced_at": None}

    monkeypatch.setattr(tool_calling_tools, "_fetch_hierarchy_context_or_raise", _fake_fetch_hierarchy_context_or_raise)
    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_employee_profile", _fake_get_profile)

    await _run_scripted_turn(
        monkeypatch, caller=CALLER_HR, user_message="Show me E777's profile.",
        tool_call_script=[("get_employee_profile", {"employee_no": "E777"})],
    )

    assert hierarchy_fetch_called["n"] == 0


@pytest.mark.asyncio
async def test_manager_get_employee_profile_for_a_non_report_still_fetches_hierarchy(monkeypatch):
    """The new _ORG_WIDE_ROLES short-circuit must NOT widen to every role --
    a manager (not org-wide) still goes through the real hierarchy fetch +
    scope check for a non-self target, same as before this fix."""
    hierarchy_fetch_called = {"n": 0}

    async def _fake_fetch_hierarchy_context_or_raise(target, token):
        hierarchy_fetch_called["n"] += 1
        return {"target_department": "Sales", "target_cost_centre": None, "manager_chain": ["SOMEONE_ELSE"]}

    monkeypatch.setattr(tool_calling_tools, "_fetch_hierarchy_context_or_raise", _fake_fetch_hierarchy_context_or_raise)

    answer, tool_results = await _run_scripted_turn(
        monkeypatch, caller=CALLER_MANAGER, user_message="Show me E999's profile.",
        tool_call_script=[("get_employee_profile", {"employee_no": "E999"})],
    )

    assert hierarchy_fetch_called["n"] == 1
    assert "error" in tool_results[0]["result"]


@pytest.mark.asyncio
async def test_list_managers_allowed_for_executive(monkeypatch):
    """Confirmed live 2026-09-13: "list out all the managers in this company" had no real tool to answer it at
    all."""
    async def _fake_list_managers(token=None):
        return {"managers": [{"employee_id": "WMI083", "name": "Girish Bhat", "direct_report_count": 3}], "last_synced_at": None}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "list_managers", _fake_list_managers)

    answer, tool_results = await _run_scripted_turn(
        monkeypatch, caller=CALLER_EXECUTIVE, user_message="List out all the managers in this company.",
        tool_call_script=[("list_managers", {})],
    )

    assert tool_results[0]["result"]["managers"][0]["employee_id"] == "WMI083"
    assert answer == "Here is your answer."


@pytest.mark.asyncio
async def test_list_managers_denied_for_manager_role(monkeypatch):
    """RBAC must not be weakened by the new tool -- Manager/Employee/HOD
    never get the company-wide managers list, same tier as list_departments."""
    called = {"n": 0}

    async def _fake_list_managers(token=None):
        called["n"] += 1
        return {"managers": [], "last_synced_at": None}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "list_managers", _fake_list_managers)

    answer, tool_results = await _run_scripted_turn(
        monkeypatch, caller=CALLER_MANAGER, user_message="List out all the managers in this company.",
        tool_call_script=[("list_managers", {})],
    )

    assert called["n"] == 0
    assert "not authorized" in tool_results[0]["result"]["error"]


@pytest.mark.asyncio
async def test_hod_denied_company_wide_managers_list(monkeypatch):
    async def _fake_list_managers(token=None):
        return {"managers": [], "last_synced_at": None}

    monkeypatch.setattr(tool_calling_tools.raw_tools, "list_managers", _fake_list_managers)

    answer, tool_results = await _run_scripted_turn(
        monkeypatch, caller=CALLER_HOD, user_message="List out all the managers in this company.",
        tool_call_script=[("list_managers", {})],
    )

    assert "not authorized" in tool_results[0]["result"]["error"]


@pytest.mark.asyncio
async def test_who_reports_to_me_via_reporting_hierarchy_returns_direct_reports_in_one_call(monkeypatch):
    """Confirmed live 2026-09-13: "who all reports to me?" and "list my direct reports" both went
    get_team_directory(manager_no=self) (fails) THEN query_employees(reporting_manager_id filter) (succeeds)."""
    async def _fake_get_hierarchy(employee_no, token=None):
        assert employee_no == "WMI699"
        return {
            "direct_reports": [{"employee_id": "WMS0062", "name": "Mohan K R"}],
            "manager_chain_entries": [], "last_synced_at": None,
        }

    monkeypatch.setattr(tool_calling_tools.raw_tools, "get_reporting_hierarchy", _fake_get_hierarchy)

    answer, tool_results = await _run_scripted_turn(
        monkeypatch, caller=CALLER_EXECUTIVE, user_message="Who all reports to me?",
        tool_call_script=[("get_reporting_hierarchy", {"employee_no": "WMI699"})],
    )

    assert tool_results[0]["result"]["direct_reports"] == [{"employee_id": "WMS0062", "name": "Mohan K R"}]
    assert answer == "Here is your answer."
