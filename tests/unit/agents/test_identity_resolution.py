"""orchestrator/identity_resolution.py -- the centralized employee-identity resolution capability."""
import asyncio

import pytest

from agentservice.app.orchestrator import identity_resolution as ir

CALLER = {"employee_id": "WMI464", "role": "manager", "department": "Project Management"}


@pytest.mark.parametrize("hint", ["WMI464", "WMUS0001", "HOD1", "HR1", "EXEC1", "E999", "EMP1006"])
def test_looks_like_employee_id_matches_letters_then_digits(hint):
    assert ir._looks_like_employee_id(hint) is True


@pytest.mark.parametrize("hint", ["Kavin D", "John", "Rahul Kumar", ""])
def test_looks_like_employee_id_rejects_plain_names(hint):
    assert ir._looks_like_employee_id(hint) is False


@pytest.mark.asyncio
async def test_resolve_employee_name_id_shaped_hint_skips_the_search_call(monkeypatch):
    async def _must_not_be_called(*, caller, token, name):
        raise AssertionError("an ID-shaped hint must never call search_employees")

    monkeypatch.setattr("app.agents.employee.tool_calling_tools.search_employees", _must_not_be_called)

    result = await ir.resolve_employee_name("wmi464", caller=CALLER, token="tok")

    assert result == {"status": "resolved", "employee_no": "WMI464", "matches": None}


@pytest.mark.asyncio
async def test_resolve_employee_name_resolves_a_single_match(monkeypatch):
    async def _search_employees(*, caller, token, name):
        assert name == "Kavin D"
        return {"results": [{"employee_id": "WMI464", "name": "Kavin D"}], "denied_count": 0}

    monkeypatch.setattr("app.agents.employee.tool_calling_tools.search_employees", _search_employees)

    result = await ir.resolve_employee_name("Kavin D", caller=CALLER, token="tok")

    assert result == {"status": "resolved", "employee_no": "WMI464", "matches": None}


@pytest.mark.asyncio
async def test_resolve_employee_name_ambiguous_returns_all_matches(monkeypatch):
    async def _search_employees(*, caller, token, name):
        return {"results": [
            {"employee_id": "WMI100", "name": "Rahul Kumar"},
            {"employee_id": "WMI200", "name": "Rahul Sharma"},
        ], "denied_count": 0}

    monkeypatch.setattr("app.agents.employee.tool_calling_tools.search_employees", _search_employees)

    result = await ir.resolve_employee_name("Rahul", caller=CALLER, token="tok")

    assert result["status"] == "ambiguous"
    assert result["employee_no"] is None
    assert len(result["matches"]) == 2


@pytest.mark.asyncio
async def test_resolve_employee_name_not_found_returns_empty_results(monkeypatch):
    async def _search_employees(*, caller, token, name):
        return {"results": [], "denied_count": 0}

    monkeypatch.setattr("app.agents.employee.tool_calling_tools.search_employees", _search_employees)

    result = await ir.resolve_employee_name("Nobody Real", caller=CALLER, token="tok")

    assert result == {"status": "not_found", "employee_no": None, "matches": None}


@pytest.mark.asyncio
async def test_resolve_employee_name_error_result_maps_to_unavailable(monkeypatch):
    async def _search_employees(*, caller, token, name):
        return {"error": "employee search is currently unavailable"}

    monkeypatch.setattr("app.agents.employee.tool_calling_tools.search_employees", _search_employees)

    result = await ir.resolve_employee_name("Kavin D", caller=CALLER, token="tok")

    assert result == {"status": "unavailable", "employee_no": None, "matches": None}


@pytest.mark.asyncio
async def test_resolve_employee_name_timeout_maps_to_unavailable(monkeypatch):
    monkeypatch.setattr(ir, "IDENTITY_RESOLUTION_TIMEOUT_SECONDS", 0.05)

    async def _hangs_forever(*, caller, token, name):
        await asyncio.sleep(10)

    monkeypatch.setattr("app.agents.employee.tool_calling_tools.search_employees", _hangs_forever)

    started = asyncio.get_event_loop().time()
    result = await ir.resolve_employee_name("Kavin D", caller=CALLER, token="tok")
    elapsed = asyncio.get_event_loop().time() - started

    assert elapsed < 1.0
    assert result == {"status": "unavailable", "employee_no": None, "matches": None}


@pytest.mark.asyncio
async def test_resolve_names_batch_resolves_each_distinct_name_exactly_once(monkeypatch):
    call_count = {"n": 0}

    async def _search_employees(*, caller, token, name):
        call_count["n"] += 1
        return {"results": [{"employee_id": "WMI464", "name": name}], "denied_count": 0}

    monkeypatch.setattr("app.agents.employee.tool_calling_tools.search_employees", _search_employees)

    results = await ir.resolve_names_batch({"Kavin D"}, caller=CALLER, token="tok")

    assert call_count["n"] == 1
    assert results["Kavin D"]["status"] == "resolved"


@pytest.mark.asyncio
async def test_resolve_names_batch_empty_set_is_a_no_op(monkeypatch):
    async def _must_not_be_called(*, caller, token, name):
        raise AssertionError("an empty name set must never call search_employees")

    monkeypatch.setattr("app.agents.employee.tool_calling_tools.search_employees", _must_not_be_called)

    result = await ir.resolve_names_batch(set(), caller=CALLER, token="tok")

    assert result == {}


@pytest.mark.asyncio
async def test_resolve_names_batch_resolves_distinct_names_concurrently(monkeypatch):
    async def _search_employees(*, caller, token, name):
        return {"results": [{"employee_id": f"ID_{name}", "name": name}], "denied_count": 0}

    monkeypatch.setattr("app.agents.employee.tool_calling_tools.search_employees", _search_employees)

    results = await ir.resolve_names_batch({"Kavin D", "Rahul K"}, caller=CALLER, token="tok")

    assert results["Kavin D"]["employee_no"] == "ID_Kavin D"
    assert results["Rahul K"]["employee_no"] == "ID_Rahul K"


def test_annotate_request_with_resolved_employee_no_op_when_none():
    assert ir.annotate_request_with_resolved_employee("what is his leave balance?", None) == "what is his leave balance?"


def test_annotate_request_with_resolved_employee_appends_note_when_set():
    result = ir.annotate_request_with_resolved_employee("what is his leave balance?", "WMI464")
    assert result.startswith("what is his leave balance?")
    assert "WMI464" in result


def test_ambiguous_name_message_lists_candidates():
    message = ir.ambiguous_name_message("Rahul", [
        {"employee_id": "WMI100", "name": "Rahul Kumar", "department": "Engineering"},
        {"employee_id": "WMI200", "name": "Rahul Sharma"},
    ])
    assert "Rahul Kumar" in message
    assert "WMI100" in message
    assert "Rahul Sharma" in message


def test_not_found_or_unavailable_message_distinguishes_the_two_cases():
    not_found = ir.not_found_or_unavailable_message("Kavin X", "not_found")
    unavailable = ir.not_found_or_unavailable_message("Kavin X", "unavailable")
    assert "couldn't find" in not_found
    assert "currently unavailable" in unavailable
