"""Content-assertion regression guards for ATTENDANCE_AGENT_SYSTEM_PROMPT (agents/attendance/prompts.py) --
confirms the guidance added for the 2026-10-01 shift-classification/summary-tool-selection audit stays present."""
from app.agents.attendance.prompts import ATTENDANCE_AGENT_SYSTEM_PROMPT


def test_get_attendance_summary_is_documented_as_an_information_tool():
    assert "get_attendance_summary(start_date, end_date)" in ATTENDANCE_AGENT_SYSTEM_PROMPT


def test_get_attendance_summary_guidance_covers_analytics_vocabulary():
    prompt = ATTENDANCE_AGENT_SYSTEM_PROMPT
    for term in ("summary", "analytics", "statistics", "comparison"):
        assert term in prompt


def test_get_attendance_summary_preferred_for_more_than_one_calendar_month():
    prompt = ATTENDANCE_AGENT_SYSTEM_PROMPT
    assert "MORE THAN ONE calendar month" in prompt
    assert "PREFER this tool" in prompt
    assert "never a repeated get_monthly_attendance loop" in prompt


def test_get_monthly_attendance_clarified_as_single_month_only():
    prompt = ATTENDANCE_AGENT_SYSTEM_PROMPT
    assert "ONE SINGLE calendar month only" in prompt
    assert "defer to get_attendance_summary" in prompt


def test_attendance_percentage_is_defined_over_working_days():
    prompt = ATTENDANCE_AGENT_SYSTEM_PROMPT
    assert "present days divided by working days" in prompt
    assert "analyze_hr_data" in prompt


def test_get_team_attendance_summary_is_documented_and_distinguished_from_get_team_attendance():
    """2026-10-09 team date-range audit fix: the new tool must be documented, preferred for date-range team
    questions, and explicit that missing records are not the same as absence and that late-in/early-out/."""
    prompt = ATTENDANCE_AGENT_SYSTEM_PROMPT
    assert "get_team_attendance_summary(start_date, end_date)" in prompt
    assert "ONE DATE only" in prompt
    assert "employees_missing_records" in prompt
    assert "NOT the same as being absent" in prompt
