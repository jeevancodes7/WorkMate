"""Questions answered without the LLM: read exactly right, or not at all."""
from datetime import date

import pytest

from app.agents.shared import instant
from app.agents.shared.access import resolve_department_scope

TODAY = date(2026, 12, 29)


@pytest.mark.parametrize("message,expected", [
    ("Who is my reporting manager?", {"kind": "manager"}),
    ("Who on my team is absent today?", {"kind": "who", "scope": "team", "status": "absent", "period": "today"}),
    ("Who is on leave next week?", {"kind": "who", "status": "on_leave", "start": date(2027, 1, 4), "end": date(2027, 1, 10)}),
    ("What percentage of my casual leave have I used this year?", {"kind": "used", "scope": "me", "leave_type": "casual"}),
    ("What is my attendance percentage last month?", {"kind": "rate", "scope": "me", "start": date(2026, 11, 1), "end": date(2026, 11, 30)}),
    ("Rank my team by leave days taken this year, lowest first", {"kind": "leave_days", "group": "employee_no", "direction": "asc"}),
    ("How many employees are in each department, in descending order?", {"kind": "headcount", "group": "department"}),
    ("What is the probability that an employee is absent on a Monday?", {"kind": "rate", "status": "absent", "weekday": "Monday"}),
    ("top 5 latecomers this month", {"kind": "who", "status": "late", "limit": 5}),
    ("show leave trends this quarter", {"kind": "leave_days", "group": "month", "start": date(2026, 10, 1)}),
])
def test_a_common_question_is_read_correctly(message, expected):
    question = instant.read_question(message, TODAY)
    assert question is not None
    assert {k: getattr(question, k) for k in expected} == expected


@pytest.mark.parametrize("message", [
    "What is Swathi Sharma's leave balance?", "who is rahul's manager", "who is my manager's manager",
    "can I take leave next week", "how many leaves can i take", "Apply for leave tomorrow", "who is not absent today",
    "who is absent today in finance", "how many days was i absent except mondays", "my attendance and leave this month",
    "how many employees will leave this year", "who has more than 10 leaves", "why was I absent today",
    "show my team's salary", "how many employees are on leave today excluding hr", "attendance percentage", "hi", "",
])
def test_anything_not_fully_understood_goes_to_the_llm(message):
    assert instant.read_question(message, TODAY) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("role,error,expected", [
    ("employee", "nobody reports to you, so there is no team to analyse", "only authorised to see your own"),
    ("manager", "not authorized to analyse the whole company", "not authorised to see company-wide"),
    ("hr", "the analysis could not be run", None),
])
async def test_a_refusal_is_explained_and_a_failure_uses_the_llm(monkeypatch, role, error, expected):
    async def _analyze(**_):
        return {"error": error}

    monkeypatch.setattr(instant, "analyze_hr_data", _analyze)
    found = await instant.answer({"employee_id": "E1", "role": role}, "how many employees in the company", "t")
    assert (found is None) if expected is None else (expected in found[0])


@pytest.mark.asyncio
async def test_my_department_is_only_answered_for_its_head(monkeypatch):
    async def _analyze(**_):
        raise AssertionError("must not be reached")

    monkeypatch.setattr(instant, "analyze_hr_data", _analyze)
    for role in ("manager", "hr", "employee"):
        assert await instant.answer({"employee_id": "E1", "role": role}, "who is on leave in my department", "t") is None


def test_no_department_means_everyone_for_hr_and_nothing_for_others():
    assert resolve_department_scope("hr", None) == (None, True)
    assert resolve_department_scope("hod", None) == (None, False)
