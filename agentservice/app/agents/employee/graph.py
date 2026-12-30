"""The Employee Information Agent: this domain's prompt, tools and wording on the
shared tool-calling loop (agents/shared/tool_loop.py)."""
from __future__ import annotations

from typing import Optional

from app.agents.employee.agent import (
    _TOOL_REGISTRY_DOMAIN,
    _TOOL_SCHEMAS,
    _build_tool_functions,
    _is_highly_confidential_question,
)
from app.agents.employee.policies import (
    HIGHLY_CONFIDENTIAL_REFUSAL,
    MAX_TOOL_CALL_ITERATIONS,
    ZERO_HALLUCINATION_RESPONSE,
)
from app.agents.employee.prompts import build_tool_calling_messages
from app.agents.shared.tool_loop import ToolLoopAgent

AGENT = ToolLoopAgent(
    domain=_TOOL_REGISTRY_DOMAIN,
    tool_functions=_build_tool_functions(),
    tool_schemas=_TOOL_SCHEMAS,
    build_messages=build_tool_calling_messages,
    fallback_answer=ZERO_HALLUCINATION_RESPONSE,
    max_iterations=MAX_TOOL_CALL_ITERATIONS,
    # Pay, bank and similar questions get a fixed refusal before any lookup or
    # LLM call (BR-EI-008).
    refuse=lambda question: HIGHLY_CONFIDENTIAL_REFUSAL if _is_highly_confidential_question(question) else None,
    prefetch_managers=False,  # its tools look up managers themselves, to report a failed lookup
    cacheable_tools=frozenset({
        "get_employee_profile", "search_employees", "get_reporting_hierarchy", "get_management_status",
        "get_direct_report_management_status", "get_team_directory", "count_employees", "get_average_tenure",
        "get_department_average_tenure", "get_tenure_distribution", "get_department_tenure_distribution",
        "get_department_gender_distribution", "query_employees", "list_departments"}),
)


async def run_employee_agent_graph(
    caller: dict, conversation_window: list[dict], token: Optional[str], model_override: Optional[str] = None,
) -> tuple[str, list[dict]]:
    return await AGENT.run(caller, conversation_window, token, model_override)
