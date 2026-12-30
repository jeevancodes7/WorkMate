"""The Employee Information Agent's tool list, and its step in the main graph.
The conversation loop itself is agents/shared/tool_loop.py. Read-only: no tool
here can change an employee's record (BR-EI-010)."""
from __future__ import annotations

import re
from functools import partial

from langchain_core.runnables import RunnableConfig

from app.agents.employee.policies import ZERO_HALLUCINATION_RESPONSE
from app.agents.shared import analysis, calculator
from app.agents.shared.node import run_domain_turn
from app.orchestrator.state import OrchestratorState

# Deterministic, pre-LLM detection of a question naming a Highly Confidential field (BR-EI-008 -- never
# disclosed to any role, no exceptions, regardless of whose record is being asked about).
_HIGHLY_CONFIDENTIAL_QUESTION_PATTERN = re.compile(
    r"\b(salary|compensation|ctc|pay grade|pay scale|"
    r"bank account|account number|iban|routing number)\b",
    re.IGNORECASE,
)


def _is_highly_confidential_question(user_question: str) -> bool:
    return bool(_HIGHLY_CONFIDENTIAL_QUESTION_PATTERN.search(user_question))


_TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "get_employee_profile",
            "description": (
                "A single employee's profile by employee number: name, designation, department, "
                "cost_centre, manager and skip-level manager, joining_date, employment_status, "
                "office_location, official_email, gender, birthday. pf_esi/visa_details/family_members "
                "come back only for the caller's own record. For any other attribute (shift, division, "
                "project code...) use query_employees; for 'is X a manager' use get_management_status."
            ),
            "parameters": {
                "type": "object",
                "properties": {"employee_no": {"type": "string"}},
                "required": ["employee_no"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_employees",
            "description": (
                "Find employees matching any of the given filters. Rows always have name, designation, "
                "department, joining date and gender. work_location, cost_center and manager fields "
                "appear only if you filter by them. For a name-only lookup this is the first call, to get "
                "the employee_no; for anything not in these rows, then call get_employee_profile."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "employee_no": {"type": "string"},
                    "department": {"type": "string"},
                    "designation": {"type": "string"},
                    "work_location": {"type": "string"},
                    "reporting_manager": {"type": "string"},
                    "cost_center": {"type": "string"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_reporting_hierarchy",
            "description": (
                "Who this employee reports to, and who reports to them -- DIRECT reports only, one level "
                "down. For 'who reports to me', 'list my direct reports' or finding a manager. Not for "
                "'how many people are under me', which means every level: use count_employees. An "
                "Employee-role caller gets only the names and IDs of their manager, HOD, CEO and founder."
            ),
            "parameters": {
                "type": "object",
                "properties": {"employee_no": {"type": "string"}},
                "required": ["employee_no"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_management_status",
            "description": (
                "Whether each given employee_no is THEMSELVES a manager (has direct reports) and how "
                "many. Works for a list or for exactly one employee ('is E123 a manager'). One call for "
                "everyone, never one per person. Anyone missing from the results is someone the caller "
                "isn't authorized to view."
            ),
            "parameters": {
                "type": "object",
                "properties": {"employee_nos": {"type": "array", "items": {"type": "string"}}},
                "required": ["employee_nos"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_direct_report_management_status",
            "description": (
                "Of the caller's OWN direct reports, how many and which are themselves managers. Also "
                "covers the caller's own direct reports' reports ('do any of them have people reporting "
                "to them'). One call, no arguments."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_team_directory",
            "description": (
                "The full list of employees under a manager (at ANY depth; the caller's own team if "
                "manager_no is omitted) or in a department, with name, designation, joining date and "
                "gender. No work location or cost centre: use query_employees for those. Manager fields "
                "appear only when scoped by manager_no. min_tenure_years=3 finds more than 3 years' "
                "experience; max_tenure_years=1 finds less than 1."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "manager_no": {"type": "string"},
                    "department": {"type": "string"},
                    "min_tenure_years": {"type": "number"},
                    "max_tenure_years": {"type": "number"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "count_employees",
            "description": (
                "The exact headcount for a manager_no (the caller's whole team at any depth if omitted), "
                "a department, has_manager or tenure; company-wide for HR/executives. Use this for any "
                "\"how many\" question. has_manager=false counts people with no manager. It can't "
                "filter by designation, gender, location or anything else: for those use "
                "analyze_hr_data (dataset employees, metric people)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "manager_no": {"type": "string"},
                    "department": {"type": "string"},
                    "has_manager": {"type": "boolean"},
                    "min_tenure_years": {"type": "number"},
                    "max_tenure_years": {"type": "number"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_average_tenure",
            "description": (
                "Exact average and median years since joining for ONE group: a department, a manager's "
                "team, or company-wide if both are omitted. Use this instead of fetching every matching "
                "employee. To compare departments use get_department_average_tenure."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "manager_no": {"type": "string"},
                    "department": {"type": "string"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_department_average_tenure",
            "description": (
                "Average and median years since joining for EVERY department in one call, e.g. which "
                "department has the highest. Never call get_average_tenure once per department. "
                "HR/executive only."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_tenure_distribution",
            "description": (
                "Headcount by years since joining (0-2, 3-5, 6-10, 10+) for ONE scope: company, "
                "department or a manager's team. Use this instead of calling count_employees once per "
                "range."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "manager_no": {"type": "string"},
                    "department": {"type": "string"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_department_tenure_distribution",
            "description": (
                "The same bands (0-2, 3-5, 6-10, 10+ years) for EVERY department in one call. Never call "
                "get_tenure_distribution once per department. HR/executive only."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_department_gender_distribution",
            "description": (
                "Male/female/unspecified headcount for EVERY department in one call, for any gender "
                "question spanning MORE THAN ONE department. unspecified means not recorded: report it. "
                "HR/executive only."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_departments",
            "description": (
                "Every department with its headcount. The only way to answer \"how many departments are "
                "there\". HR/executive only."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_managers",
            "description": (
                "Every active employee, company-wide, who has at least one direct report, with how many. "
                "For managers in one team or department, get its people first and use "
                "get_management_status. HR/executive only."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_employees",
            "description": (
                "Employee lookup for anything not covered above. Filter by name, employee_id, department, "
                "designation, office_location, cost_centre, reporting_manager_id, gender, "
                "employment_status, joining_date, birthday, years_in_job, years_in_service, "
                "relevant_experience, prev_experience, probation_period, or any other HR attribute the "
                "user names, in lowercase with underscores (\"claim reviewer\" -> claim_reviewer). filters: "
                "list of {field, operator, value}, operator eq/neq/gt/gte/lt/lte/contains/in, all must "
                "match. For a count, average, sum, min or max use aggregate {type, field}, with group_by "
                "if needed: listed rows are capped. If a result lacks a field, it isn't held."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "filters": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "field": {"type": "string"},
                                "operator": {
                                    "type": "string",
                                    "enum": ["eq", "neq", "gt", "gte", "lt", "lte", "contains", "in"],
                                },
                                "value": {},
                            },
                        },
                    },
                    "group_by": {"type": "string"},
                    "aggregate": {
                        "type": "object",
                        "properties": {
                            "type": {"type": "string", "enum": ["count", "avg", "sum", "min", "max"]},
                            "field": {"type": "string"},
                        },
                    },
                    "sort": {
                        "type": "object",
                        "properties": {
                            "field": {"type": "string"},
                            "direction": {"type": "string", "enum": ["asc", "desc"]},
                        },
                    },
                    "limit": {"type": "number"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_current_date",
            "description": "Today's date. Always call this for \"today\"/\"now\"/duration questions.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    analysis.SCHEMA,
    calculator.SCHEMA,
]


_TOOL_REGISTRY_DOMAIN = "employee_information"


def _build_tool_functions() -> dict:
    """Tool name -> function, for every tool described above."""
    from app.agents.employee import tool_calling_tools

    shared = {"analyze_hr_data": analysis.analyze_hr_data, "calculate": calculator.calculate}
    names = [schema["function"]["name"] for schema in _TOOL_SCHEMAS]
    return {name: shared.get(name) or getattr(tool_calling_tools, name) for name in names}


async def tool_calling_agent_node(state: OrchestratorState, config: RunnableConfig) -> dict:
    """The "employee_information_agent" step of orchestrator/graph.py."""
    # Imported here because graph.py imports this module's tool schemas.
    from app.agents.employee.graph import run_employee_agent_graph

    return await run_domain_turn(
        state, config, domain="employee_information", fallback_answer=ZERO_HALLUCINATION_RESPONSE,
        run_agent=partial(run_employee_agent_graph, model_override=state.get("model_override")))
