"""The Attendance Agent's tool list, and its step in the main graph. The
conversation loop is agents/shared/tool_loop.py and the permission checks are
agents/shared/access.py."""
from __future__ import annotations

import logging

from langchain_core.runnables import RunnableConfig

from app.agents.attendance.prompts import ZERO_HALLUCINATION_RESPONSE
from app.agents.shared import analysis, calculator
from app.agents.shared.node import run_domain_turn
from app.orchestrator.state import OrchestratorState

logger = logging.getLogger("agentservice.agents.attendance")


MAX_TOOL_CALL_ITERATIONS = 20

_VALIDATE_TOOL = "validate_regularization_request"
_EXECUTE_TOOLS = {"submit_regularization_request", "withdraw_regularization_request", "approve_regularization_request", "reject_regularization_request"}


_TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "get_daily_attendance",
        "description": (
            "Attendance record for one date. Omit employee_no for the requester's own record. Provide "
            "another employee's employee_no to look up theirs -- allowed for a direct report (manager), "
            "anyone in your department (HOD), or anyone (HR/executive); refused otherwise."
        ),
        "parameters": {"type": "object", "properties": {
            "date": {"type": "string", "description": "YYYY-MM-DD"}, "employee_no": {"type": "string"},
        }, "required": ["date"]},
    }},
    {"type": "function", "function": {
        "name": "get_monthly_attendance",
        "description": (
            "Attendance summary and daily records for one month. Omit employee_no for the requester's own; "
            "provide another employee's within your authorized scope for theirs."
        ),
        "parameters": {"type": "object", "properties": {
            "month": {"type": "string", "description": "YYYY-MM"}, "employee_no": {"type": "string"},
        }, "required": ["month"]},
    }},
    {"type": "function", "function": {
        "name": "get_attendance_summary",
        "description": (
            "Attendance summary/insights over a date range -- use this for a monthly summary, a "
            "date-range summary, or a yearly attendance summary (e.g. \"this year\"/\"Jan to Sep\"), "
            "instead of calling get_monthly_attendance repeatedly or get_attendance_history for a long "
            "range. Returns day counts by status (present/holiday/leave/off), counts of lateIn/earlyOut/"
            "exception/penalty days, and average work hours/in-time/out-time/work-hours-diff for the "
            "period. Omit employee_no for the requester's own; provide another employee's within your "
            "authorized scope for theirs."
        ),
        "parameters": {"type": "object", "properties": {
            "start_date": {"type": "string", "description": "YYYY-MM-DD"}, "end_date": {"type": "string", "description": "YYYY-MM-DD"},
            "employee_no": {"type": "string"},
        }, "required": ["start_date", "end_date"]},
    }},
    {"type": "function", "function": {
        "name": "get_team_attendance",
        "description": (
            "The caller's OWN direct reports' attendance for one date (managers/HR/executive only) -- "
            "never an arbitrary department or the whole organization; use get_department_attendance_summary "
            "for that instead. Each entry includes the employee's name -- use it (not employee_no) to "
            "identify who a record belongs to, and reuse the matching employee_no for a follow-up "
            "question about that team member."
        ),
        "parameters": {"type": "object", "properties": {"date": {"type": "string", "description": "YYYY-MM-DD"}}, "required": ["date"]},
    }},
    {"type": "function", "function": {
        "name": "get_team_attendance_summary",
        "description": (
            "The caller's OWN reporting hierarchy's (any depth, managers/HR/executive only) attendance "
            "SUMMARY over a date range -- use this instead of get_team_attendance for a monthly, "
            "multi-month, yearly, or date-range team question, a team comparison, team averages, or a "
            "team shift distribution. Returns team-wide and per-employee day counts by status "
            "(present/absent/on_leave/holiday/weekend/upcoming), average working hours (with the basis "
            "day count it's computed over), shift-wise day counts, and coverage information "
            "(authorized_team_size, employees_with_records, employees_missing_records -- an employee with "
            "no returned records is MISSING data, not absent; never say they were absent). Does NOT "
            "include late-in, early-out, exception, penalty counts, or an attendance percentage -- the "
            "`note` field explains why; never estimate these yourself. Each employee entry includes the "
            "employee's name -- use it (not employee_no) to identify who a row belongs to."
        ),
        "parameters": {"type": "object", "properties": {
            "start_date": {"type": "string", "description": "YYYY-MM-DD"}, "end_date": {"type": "string", "description": "YYYY-MM-DD"},
        }, "required": ["start_date", "end_date"]},
    }},
    {"type": "function", "function": {
        "name": "get_department_attendance_summary",
        "description": (
            "Attendance aggregated across a whole department for one date -- counts of present/absent/"
            "on_leave/holiday/weekend, plus each employee's own status. Give department to scope it to "
            "one department (HOD: only their own department; HR/executive: any department). Omit "
            "department for the WHOLE ORGANIZATION at once (HR/executive only) -- this is a full "
            "company-wide scan and can be slow for a large organization; prefer naming one department "
            "when the question is about one. Managers and employees are not authorized for this -- "
            "get_team_attendance covers a manager's own direct reports instead."
        ),
        "parameters": {"type": "object", "properties": {
            "date": {"type": "string", "description": "YYYY-MM-DD"},
            "department": {"type": "string", "description": "Omit for the whole organization (HR/executive only)."},
        }, "required": ["date"]},
    }},
    {"type": "function", "function": {
        "name": "get_attendance_status",
        "description": (
            "Just this employee's status (present/absent/half_day/on_leave/etc.) for one date -- a quick "
            "\"am I present today\" answer, without punch times. Omit employee_no for the requester's own; "
            "provide another employee's within your authorized scope for theirs."
        ),
        "parameters": {"type": "object", "properties": {
            "date": {"type": "string", "description": "YYYY-MM-DD"}, "employee_no": {"type": "string"},
        }, "required": ["date"]},
    }},
    {"type": "function", "function": {
        "name": "get_swipe_details",
        "description": (
            "Just this employee's check-in/check-out punch times for one date. Omit employee_no for the "
            "requester's own; provide another employee's within your authorized scope for theirs."
        ),
        "parameters": {"type": "object", "properties": {
            "date": {"type": "string", "description": "YYYY-MM-DD"}, "employee_no": {"type": "string"},
        }, "required": ["date"]},
    }},
    {"type": "function", "function": {
        "name": "get_attendance_history",
        "description": (
            "Attendance records over a date range (use for a period that isn't a whole calendar month -- "
            "for a full month, get_monthly_attendance already includes the present/absent/late/missing-punch "
            "rollup). Omit employee_no for the requester's own; provide another employee's within your "
            "authorized scope for theirs."
        ),
        "parameters": {"type": "object", "properties": {
            "start_date": {"type": "string", "description": "YYYY-MM-DD"}, "end_date": {"type": "string", "description": "YYYY-MM-DD"},
            "employee_no": {"type": "string"},
        }, "required": ["start_date", "end_date"]},
    }},
    {"type": "function", "function": {
        "name": "get_working_hours",
        "description": (
            "Working hours per day over a date range, plus the total -- use this instead of summing "
            "get_attendance_history's records yourself. Omit employee_no for the requester's own; provide "
            "another employee's within your authorized scope for theirs."
        ),
        "parameters": {"type": "object", "properties": {
            "start_date": {"type": "string", "description": "YYYY-MM-DD"}, "end_date": {"type": "string", "description": "YYYY-MM-DD"},
            "employee_no": {"type": "string"},
        }, "required": ["start_date", "end_date"]},
    }},
    {"type": "function", "function": {
        "name": "get_attendance_exceptions",
        "description": (
            "Attendance anomalies (absent, missing check-in/out, incomplete attendance, minimum-hours) "
            "over a date range, from authoritative data. Always call this for \"why am I marked absent\"/"
            "\"do I have any exceptions\" -- never guess a reason yourself. Omit employee_no for the "
            "requester's own; provide another employee's within your authorized scope for theirs."
        ),
        "parameters": {"type": "object", "properties": {
            "start_date": {"type": "string", "description": "YYYY-MM-DD"}, "end_date": {"type": "string", "description": "YYYY-MM-DD"},
            "employee_no": {"type": "string"},
        }, "required": ["start_date", "end_date"]},
    }},
    {"type": "function", "function": {
        "name": "get_shift_details",
        "description": (
            "This employee's applicable shift for a date. Omit employee_no for the requester's own; "
            "provide another employee's within your authorized scope for theirs."
        ),
        "parameters": {"type": "object", "properties": {
            "date": {"type": "string", "description": "YYYY-MM-DD"}, "employee_no": {"type": "string"},
        }, "required": ["date"]},
    }},
    {"type": "function", "function": {
        "name": "get_pending_team_regularization_requests",
        "description": (
            "PENDING regularization requests awaiting a decision -- the caller's own direct reports "
            "(managers), or org-wide (HR/executive). Use this to find a request's ID before "
            "approve_regularization_request/reject_regularization_request when the person doesn't already "
            "give you one. For a manager's direct reports, each entry includes the employee's name."
        ),
        "parameters": {"type": "object", "properties": {}},
    }},
    {"type": "function", "function": {
        "name": "get_regularization_status",
        "description": (
            "Status and details of a specific regularization request, by its request_id -- the requester's "
            "own, or one belonging to someone within your authorized scope (direct report/department/"
            "org-wide, per your role)."
        ),
        "parameters": {"type": "object", "properties": {"request_id": {"type": "integer"}}, "required": ["request_id"]},
    }},
    {"type": "function", "function": {
        "name": "validate_regularization_request",
        "description": (
            "Check whether an attendance regularization request would be valid WITHOUT creating it. "
            "Always call this first and show the result before calling submit_regularization_request."
        ),
        "parameters": {"type": "object", "properties": {
            "date": {"type": "string", "description": "YYYY-MM-DD, must not be in the future"},
            "check_in": {"type": "string", "description": "HH:MM 24-hour"},
            "check_out": {"type": "string", "description": "HH:MM 24-hour"},
            "reason": {"type": "string"},
        }, "required": ["date", "check_in", "check_out", "reason"]},
    }},
    {"type": "function", "function": {
        "name": "submit_regularization_request",
        "description": (
            "Actually create the regularization request. Requires confirmation_token from a "
            "validate_regularization_request call made THIS turn with the exact same parameters."
        ),
        "parameters": {"type": "object", "properties": {
            "date": {"type": "string"}, "check_in": {"type": "string"}, "check_out": {"type": "string"},
            "reason": {"type": "string"}, "confirmation_token": {"type": "string"},
        }, "required": ["date", "check_in", "check_out", "reason", "confirmation_token"]},
    }},
    {"type": "function", "function": {
        "name": "withdraw_regularization_request",
        "description": "Withdraw the caller's own still-pending regularization request, by its request_id.",
        "parameters": {"type": "object", "properties": {"request_id": {"type": "integer"}}, "required": ["request_id"]},
    }},
    {"type": "function", "function": {
        "name": "approve_regularization_request",
        "description": "Manager action: approve a direct report's pending regularization request.",
        "parameters": {"type": "object", "properties": {"request_id": {"type": "integer"}}, "required": ["request_id"]},
    }},
    {"type": "function", "function": {
        "name": "reject_regularization_request",
        "description": "Manager action: reject a direct report's pending regularization request.",
        "parameters": {"type": "object", "properties": {"request_id": {"type": "integer"}}, "required": ["request_id"]},
    }},
    {"type": "function", "function": {
        "name": "get_current_date",
        "description": "Today's date. Always call this for \"today\"/relative-date questions.",
        "parameters": {"type": "object", "properties": {}},
    }},
    analysis.SCHEMA,
    calculator.SCHEMA,
]


_TOOL_REGISTRY_DOMAIN = "attendance"


def _build_tool_functions() -> dict:
    """Tool name -> function, for every tool described above."""
    from app.agents.attendance import tool_calling_tools

    shared = {"analyze_hr_data": analysis.analyze_hr_data, "calculate": calculator.calculate}
    names = [schema["function"]["name"] for schema in _TOOL_SCHEMAS]
    return {name: shared.get(name) or getattr(tool_calling_tools, name) for name in names}


async def attendance_agent_node(state: OrchestratorState, config: RunnableConfig) -> dict:
    """The "attendance_agent" step of orchestrator/graph.py."""
    # Imported here because graph.py imports this module's tool schemas.
    from app.agents.attendance.graph import run_attendance_agent_graph

    return await run_domain_turn(state, config, domain="attendance", run_agent=run_attendance_agent_graph,
                                 fallback_answer=ZERO_HALLUCINATION_RESPONSE)
