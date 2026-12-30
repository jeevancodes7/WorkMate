"""Answers a message that asks about more than one area, e.g. "my leave balance and my attendance": each area's
agent runs at the same time, and their checked answers are joined."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Optional

from langchain_core.runnables import RunnableConfig

from app.audit import audit_client
from app.config import MULTI_DOMAIN_DISPATCH_TIMEOUT_SECONDS
from app.orchestrator.identity_resolution import annotate_request_with_resolved_employee
from app.orchestrator.state import OrchestratorState, caller_of
from app.validation.output_guard import check_tool_calling_output

logger = logging.getLogger("agentservice.orchestrator.multi_domain")

_WINDOW = 4  # recent messages each agent sees

_LABELS = {"employee_information": "employee information", "leave": "leave", "attendance": "attendance"}
_FAILURES = {
    "timeout": "I wasn't able to retrieve your {} details in time -- please try again.",
    "blocked": "I couldn't safely verify your {} details this time -- please try again or contact HR.",
    "failed": "I wasn't able to retrieve your {} details right now -- please try again.",
}


async def _run_one_domain(
    domain: str, request: str, caller: dict, history: list[dict], token: Optional[str], employee_no: Optional[str],
) -> dict:
    """One area's answer. A failure here never stops the other areas."""
    from app.agents.attendance.graph import run_attendance_agent_graph
    from app.agents.employee.graph import run_employee_agent_graph
    from app.agents.leave.graph import run_leave_agent_graph

    run_agent = {"employee_information": run_employee_agent_graph, "leave": run_leave_agent_graph,
                 "attendance": run_attendance_agent_graph}[domain]
    request = annotate_request_with_resolved_employee(request, employee_no)
    result = {"domain": domain, "text": None, "tool_results": []}
    try:
        answer, tool_results = await asyncio.wait_for(
            run_agent(caller, [*history, {"role": "user", "content": request}], token),
            timeout=MULTI_DOMAIN_DISPATCH_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        logger.warning("%s timed out", domain)
        return {**result, "status": "timeout"}
    except Exception:
        logger.exception("%s failed", domain)
        return {**result, "status": "failed"}

    result["tool_results"] = tool_results
    check = check_tool_calling_output(answer, tool_results, caller, request)
    if not check.passed:
        logger.warning("%s answer failed its check: %s", domain, check.reason)
        return {**result, "status": "blocked"}
    return {**result, "status": "success", "text": answer}


def _paragraph(result: dict) -> str:
    if result["status"] == "success":
        return result["text"]
    return _FAILURES[result["status"]].format(_LABELS.get(result["domain"], result["domain"]))


async def multi_domain_dispatch_node(state: OrchestratorState, config: RunnableConfig) -> dict:
    token = (config.get("configurable") or {}).get("token")
    audit_id = await audit_client.open_audit(state)
    history = [{"role": m["role"], "content": m["content"]} for m in state["messages"][-_WINDOW:-1]]
    employee_nos = state.get("resolved_employee_nos") or {}
    started = time.perf_counter()
    results = await asyncio.gather(*(
        _run_one_domain(part["domain"], part["request"], caller_of(state), history, token, employee_nos.get(part["domain"]))
        for part in state.get("intent_decomposition") or []))
    logger.info("multi-domain dispatch completed", extra={
        "domain_statuses": {r["domain"]: r["status"] for r in results},
        "duration_ms": round((time.perf_counter() - started) * 1000, 1)})
    return {
        "audit_id": audit_id,
        "pending_response_text": "\n\n".join(_paragraph(r) for r in results),
        "tool_call_results": [t for r in results for t in r["tool_results"]],
    }
