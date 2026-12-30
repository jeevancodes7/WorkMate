"""The three agents' steps of the main graph: open the audit record,
run the domain's agent, and hand its draft on. orchestrator/graph.py checks
the draft and completes the audit record afterwards."""
from __future__ import annotations

import logging
from typing import Awaitable, Callable

from langchain_core.runnables import RunnableConfig

from app.audit import audit_client
from app.orchestrator.state import OrchestratorState, caller_of

logger = logging.getLogger("agentservice.agents.node")

_WINDOW = 4  # recent messages the agent sees


async def run_domain_turn(
    state: OrchestratorState, config: RunnableConfig, *, domain: str,
    run_agent: Callable[..., Awaitable[tuple[str, list[dict]]]], fallback_answer: str,
) -> dict:
    from app.orchestrator.identity_resolution import annotate_request_with_resolved_employee

    token = (config.get("configurable") or {}).get("token")
    caller = caller_of(state)

    audit_id = await audit_client.open_audit(state)
    window = [{"role": m["role"], "content": m["content"]} for m in state["messages"][-_WINDOW:]]
    # A name in the question was already looked up (resolve_identities_node).
    # Only this copy is annotated; the conversation keeps the user's words.
    resolved = (state.get("resolved_employee_nos") or {}).get(domain)
    if resolved and window:
        window[-1]["content"] = annotate_request_with_resolved_employee(window[-1]["content"], resolved)

    try:
        answer, tool_results = await run_agent(caller, window, token)
    except Exception:
        logger.exception("%s agent failed", domain)
        if audit_id is not None:
            await audit_client._complete(
                audit_id, response_status="ERROR", ai_confidence_status="UNVERIFIED", response_category="E")
        return {"messages": [{"role": "assistant", "content": fallback_answer}], "response_category": "D",
                "audit_id": audit_id}
    return {
        "pending_response_text": answer, "pending_intro_text": answer,
        "pending_target_employee_no": caller["employee_id"], "tool_call_results": tool_results,
        "audit_id": audit_id,
    }
