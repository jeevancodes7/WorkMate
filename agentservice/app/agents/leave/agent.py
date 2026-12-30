"""The Leave Agent's tool list, and its step in the main graph. The
conversation loop is agents/shared/tool_loop.py and the permission checks are
agents/shared/access.py."""
from __future__ import annotations

import logging

from langchain_core.runnables import RunnableConfig

from app.agents.leave.prompts import ZERO_HALLUCINATION_RESPONSE
from app.agents.shared import analysis, calculator
from app.agents.shared.node import run_domain_turn
from app.orchestrator.state import OrchestratorState

logger = logging.getLogger("agentservice.agents.leave")


MAX_TOOL_CALL_ITERATIONS = 20


_TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "get_leave_balance",
        "description": (
            "Leave balance (granted/consumed/pending/available per leave type) for a given year. Omit employee_no "
            "for the requester's own balance. Provide another employee's employee_no to look up theirs -- "
            "allowed for a direct report (manager), anyone in your department (HOD), or anyone (HR/executive); "
            "refused otherwise."
        ),
        "parameters": {"type": "object", "properties": {
            "employee_no": {"type": "string"}, "year": {"type": "integer"},
        }, "required": ["year"]},
    }},
    {"type": "function", "function": {
        "name": "get_leave_history",
        "description": (
            "Past and pending leave requests. Omit employee_no for the requester's own history. Provide "
            "another employee's employee_no to look up theirs -- same authorized-scope rule as get_leave_balance."
        ),
        "parameters": {"type": "object", "properties": {"employee_no": {"type": "string"}}, "required": []},
    }},
    {"type": "function", "function": {
        "name": "get_team_leave_calendar",
        "description": (
            "Leave for the caller's OWN direct reports (managers/HR/executive only) over a date range -- "
            "never an arbitrary department or the whole organization; use get_department_leave_calendar for "
            "that instead. Omit start_date/end_date for the next 30 days by default. Each entry includes the "
            "employee's name -- use it (not employee_no) to identify who a request belongs to when "
            "answering, and reuse the matching employee_no if the person then asks a follow-up question "
            "about that specific team member (e.g. their balance)."
        ),
        "parameters": {"type": "object", "properties": {
            "start_date": {"type": "string", "description": "YYYY-MM-DD, defaults to today"},
            "end_date": {"type": "string", "description": "YYYY-MM-DD, defaults to 30 days from today"},
        }},
    }},
    {"type": "function", "function": {
        "name": "get_department_leave_calendar",
        "description": (
            "Leave aggregated across a whole department over a date range -- who's on/took leave, and what "
            "type. Give department to scope it to one department (HOD: only their own department; HR/"
            "executive: any department). Omit department for the WHOLE ORGANIZATION at once (HR/executive "
            "only). Omit start_date/end_date for the next 30 days by default. Managers and employees are not "
            "authorized for this -- get_team_leave_calendar covers a manager's own direct reports instead."
        ),
        "parameters": {"type": "object", "properties": {
            "department": {"type": "string", "description": "Omit for the whole organization (HR/executive only)."},
            "start_date": {"type": "string", "description": "YYYY-MM-DD, defaults to today"},
            "end_date": {"type": "string", "description": "YYYY-MM-DD, defaults to 30 days from today"},
        }},
    }},
    {"type": "function", "function": {
        "name": "get_pending_team_leave_requests",
        "description": (
            "PENDING leave requests awaiting a decision -- the caller's own direct reports (managers), "
            "or org-wide (HR/executive). For a manager's direct reports, each entry includes the "
            "employee's name."
        ),
        "parameters": {"type": "object", "properties": {}},
    }},
    {"type": "function", "function": {
        "name": "get_leave_types",
        "description": (
            "The leave types applicable to one employee for a given year (e.g. Earned Leave, Casual Leave, "
            "Sick Leave) -- read from the HR system, not guessed. Returns ONLY each type's name, never "
            "entitlement/consumed/available/pending numbers -- call get_leave_balance instead for those. Omit "
            "employee_no for the requester's own applicable types; provide another employee's employee_no to "
            "look up theirs -- same authorized-scope rule as get_leave_balance. Omit year for the current year."
        ),
        "parameters": {"type": "object", "properties": {
            "employee_no": {"type": "string"}, "year": {"type": "integer"},
        }},
    }},
    {"type": "function", "function": {
        "name": "get_leave_calendar",
        "description": (
            "Pending/approved leave within a date range -- for planning questions like \"can I take leave "
            "next Friday\" or \"what leave do I already have booked in December\". Omit employee_no for the "
            "requester's own calendar; provide another employee's within your authorized scope for theirs."
        ),
        "parameters": {"type": "object", "properties": {
            "start_date": {"type": "string", "description": "YYYY-MM-DD"}, "end_date": {"type": "string", "description": "YYYY-MM-DD"},
            "employee_no": {"type": "string"},
        }, "required": ["start_date", "end_date"]},
    }},
    {"type": "function", "function": {
        "name": "get_holiday_calendar",
        "description": "Applicable holidays for a date range, optionally filtered by location -- for \"is there a holiday next week\" or \"what holidays are there in December\".",
        "parameters": {"type": "object", "properties": {
            "start_date": {"type": "string", "description": "YYYY-MM-DD"}, "end_date": {"type": "string", "description": "YYYY-MM-DD"},
            "location": {"type": "string"},
        }, "required": ["start_date", "end_date"]},
    }},
    {"type": "function", "function": {
        "name": "get_leave_request_status",
        "description": (
            "Status and details of a specific leave request, by its request_id -- the requester's own, or "
            "one belonging to someone within your authorized scope (direct report/department/org-wide, "
            "per your role)."
        ),
        "parameters": {"type": "object", "properties": {"request_id": {"type": "integer"}}, "required": ["request_id"]},
    }},
    {"type": "function", "function": {
        "name": "get_current_date",
        "description": "Today's date. Always call this for \"today\"/relative-date leave requests.",
        "parameters": {"type": "object", "properties": {}},
    }},
    analysis.SCHEMA,
    calculator.SCHEMA,
]


_TOOL_REGISTRY_DOMAIN = "leave"


def _build_tool_functions() -> dict:
    """Tool name -> function, for every tool described above."""
    from app.agents.leave import tool_calling_tools

    shared = {"analyze_hr_data": analysis.analyze_hr_data, "calculate": calculator.calculate}
    names = [schema["function"]["name"] for schema in _TOOL_SCHEMAS]
    return {name: shared.get(name) or getattr(tool_calling_tools, name) for name in names}


async def leave_agent_node(state: OrchestratorState, config: RunnableConfig) -> dict:
    """The "leave_agent" step of orchestrator/graph.py."""
    # Imported here because graph.py imports this module's tool schemas.
    from app.agents.leave.graph import run_leave_agent_graph

    return await run_domain_turn(state, config, domain="leave", run_agent=run_leave_agent_graph,
                                 fallback_answer=ZERO_HALLUCINATION_RESPONSE)
