"""The main graph for one user message:

input guard -> supervisor (which area?) -> find the person named, if any -> that area's agent
-> check the draft answer against the data -> send it, or a fixed "can't verify that" reply."""
from __future__ import annotations

import logging
from typing import Any, Optional

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.agents.attendance.agent import attendance_agent_node
from app.agents.attendance.prompts import ZERO_HALLUCINATION_RESPONSE as ATTENDANCE_FALLBACK
from app.agents.employee.agent import tool_calling_agent_node
from app.agents.employee.policies import (
    AGENT_SELF_DESCRIPTION, INPUT_GUARD_REJECTION_RESPONSE, ZERO_HALLUCINATION_RESPONSE,
)
from app.agents.leave.agent import leave_agent_node
from app.agents.leave.prompts import ZERO_HALLUCINATION_RESPONSE as LEAVE_FALLBACK
from app.audit import audit_client
from app.guardrails.input_guard import check_input
from app.orchestrator.fast_route import obvious_topic
from app.orchestrator.identity_resolution import (
    ambiguous_name_message, not_found_or_unavailable_message, resolve_names_batch,
)
from app.orchestrator.multi_domain import multi_domain_dispatch_node
from app.orchestrator.router import SUPPORTED_INTENTS, decompose_intents
from app.orchestrator.state import OrchestratorState, caller_of
from app.validation.output_guard import check_tool_calling_output

logger = logging.getLogger("agentservice.orchestrator.graph")

MULTI_DOMAIN_INTENT = "multi_domain"
IDENTITY_UNRESOLVED = "identity_unresolved"


def _reply(text: str, category: str, **updates: Any) -> dict:
    return {"messages": [{"role": "assistant", "content": text}], "response_category": category, **updates}


# --- Input guard ------------------------------------------------------------

def input_guard_node(state: OrchestratorState) -> dict:
    is_safe, reason = check_input(state.get("raw_prompt") or "")
    return {"input_guard_flagged": not is_safe, "input_guard_reason": reason}


def route_after_input_guard(state: OrchestratorState) -> str:
    return "input_rejected_response" if state.get("input_guard_flagged") else "supervisor"


async def input_rejected_response_node(state: OrchestratorState) -> dict:
    """A fixed reply with no LLM call, so an injection attempt has nothing to manipulate."""
    logger.warning("input guardrail flagged a request", extra={"reason": state.get("input_guard_reason")})
    audit_id = await audit_client.open_audit(state)
    if audit_id is not None:
        await audit_client.audit_blocked(audit_id, response=INPUT_GUARD_REJECTION_RESPONSE)
    return _reply(INPUT_GUARD_REJECTION_RESPONSE, "E")


# --- Supervisor: which area is this about? ----------------------------------

def _latest(messages: list[dict], role: str) -> Optional[str]:
    return next((m.get("content") for m in reversed(messages) if m.get("role") == role), None)


def _previous_assistant_message(messages: list[dict]) -> Optional[str]:
    """Our last reply, which the new message may be answering."""
    return _latest(messages[:-1], "assistant")


async def supervisor_node(state: OrchestratorState) -> dict:
    """Obvious questions are routed by keywords, the rest by the LLM."""
    message = _latest(state["messages"], "user") or ""
    last_named = state.get("last_named_employee_hint")
    topic = obvious_topic(message, talking_about_someone=bool(last_named))
    if topic:
        parts = [{"domain": topic, "intent": topic, "request": message, "target_hint": None}]
    else:
        previous = state.get("intent")
        parts = await decompose_intents(
            message, previous_domain=previous if previous in SUPPORTED_INTENTS else None,
            previous_assistant_message=_previous_assistant_message(state["messages"]), previous_target_hint=last_named)

    intent = MULTI_DOMAIN_INTENT if len(parts) > 1 else parts[0]["domain"]
    needs_parts = intent in (MULTI_DOMAIN_INTENT, "leave", "attendance")
    update = {"intent": intent, "intent_decomposition": parts if needs_parts else None}
    named = next((p["target_hint"] for p in parts if p.get("target_hint")), None)
    if named:
        update["last_named_employee_hint"] = named
    return update


def route_after_intent(state: OrchestratorState) -> str:
    return state["intent"]


def meta_question_response_node(state: OrchestratorState) -> dict:
    """A question about the assistant itself gets a fixed description."""
    return _reply(AGENT_SELF_DESCRIPTION, "A")


# --- Who is the question about? ---------------------------------------------

async def resolve_identities_node(state: OrchestratorState, config: RunnableConfig) -> dict:
    """Turns each name into an employee number once, before any leave or attendance agent runs. If a name
    matches nobody or several people, the user is asked instead of guessing."""
    names = {p["domain"]: p["target_hint"] for p in state.get("intent_decomposition") or []
             if p.get("domain") in ("leave", "attendance") and p.get("target_hint")}
    if not names:
        return {"identity_resolution_status": "ok", "resolved_employee_nos": None}

    token = (config.get("configurable") or {}).get("token")
    found = await resolve_names_batch(set(names.values()), caller=caller_of(state), token=token)
    for name, result in found.items():
        if result["status"] != "resolved":
            message = (ambiguous_name_message(name, result["matches"]) if result["status"] == "ambiguous"
                       else not_found_or_unavailable_message(name, result["status"]))
            return {"identity_resolution_status": result["status"], "identity_resolution_message": message}
    return {"identity_resolution_status": "ok",
            "resolved_employee_nos": {domain: found[name]["employee_no"] for domain, name in names.items()}}


def identity_resolution_response_node(state: OrchestratorState) -> dict:
    return _reply(state.get("identity_resolution_message")
                  or "I couldn't resolve who you're asking about -- please rephrase with an employee ID.", "A")


def route_after_identity_resolution(state: OrchestratorState) -> str:
    return state["intent"] if state.get("identity_resolution_status") == "ok" else IDENTITY_UNRESOLVED


# --- Check the draft and reply ----------------------------------------------

def _check_draft(state: OrchestratorState):
    return check_tool_calling_output(
        state.get("pending_response_text"), state.get("tool_call_results") or [], caller_of(state), state.get("raw_prompt"))


def route_after_validation(state: OrchestratorState) -> str:
    """No draft means the turn already has its final reply, so it passes straight through."""
    if state.get("pending_response_text") is None or _check_draft(state).passed:
        return "compose_response"
    return "escalate_response"


# Fields that belong to one turn only.
_TURN_FIELDS = (
    "pending_response_text", "pending_last_synced_at", "pending_target_employee_no", "pending_intro_text",
    "pending_response_blocks", "tool_call_results", "resolved_employee_nos", "identity_resolution_status",
    "identity_resolution_message")


async def compose_response(state: OrchestratorState) -> dict:
    text = state.get("pending_response_text")
    if text is None:
        return {"final_blocks": None, "final_provenance": None}
    if state.get("audit_id") is not None:
        async with audit_client.completing_audit(
            state["audit_id"], employee_id_queried=state.get("pending_target_employee_no"), authorization_result="ALLOWED",
        ) as audit:
            audit.response = text
            audit.response_category = "A"
            audit.ai_confidence_status = "VERIFIED"
            audit.escalation_status = "NONE"
    intro = state.get("pending_intro_text")
    return _reply(
        text, "A", **dict.fromkeys(_TURN_FIELDS),
        final_blocks=([{"type": "text", "content": intro}] if intro else []) + (state.get("pending_response_blocks") or []),
        final_provenance={"source": "HRMS", "synced_at": state.get("pending_last_synced_at"), "stale": False})


async def escalate_response(state: OrchestratorState) -> dict:
    """The draft failed its check, so the user gets this area's fixed "can't verify that" reply instead."""
    check = _check_draft(state)
    logger.warning("draft answer failed its check -- category=%s reason=%r answer=%r",
                   check.category, check.reason, state.get("pending_response_text"))
    if state.get("audit_id") is not None:
        await audit_client._complete(
            state["audit_id"], response_status="COMPLETE", response_category="D",
            ai_confidence_status="UNVERIFIED", escalation_status="NONE")
    text = {"leave": LEAVE_FALLBACK, "attendance": ATTENDANCE_FALLBACK}.get(state.get("intent"), ZERO_HALLUCINATION_RESPONSE)
    return _reply(text, "D", **dict.fromkeys(_TURN_FIELDS), final_blocks=None, final_provenance=None)


# --- The graph --------------------------------------------------------------

def build_graph(checkpointer: Optional[BaseCheckpointSaver] = None) -> CompiledStateGraph:
    builder = StateGraph(OrchestratorState)
    builder.add_node("input_guard", input_guard_node)
    builder.add_node("supervisor", supervisor_node)
    builder.add_node("resolve_identities", resolve_identities_node)
    builder.add_node("compose_response", compose_response)
    builder.add_node("escalate_response", escalate_response)

    builder.add_edge(START, "input_guard")
    builder.add_conditional_edges("input_guard", route_after_input_guard, ["supervisor", "input_rejected_response"])
    builder.add_conditional_edges("supervisor", route_after_intent, {
        "leave": "resolve_identities", "attendance": "resolve_identities", MULTI_DOMAIN_INTENT: "resolve_identities",
        "meta_question": "meta_question_response",
        # Greetings and unclear or off-topic messages also go to the general agent.
        **dict.fromkeys(("employee_information", "unclear", "off_topic", "greeting"), "employee_information_agent"),
    })
    builder.add_conditional_edges("resolve_identities", route_after_identity_resolution, {
        "leave": "leave_agent", "attendance": "attendance_agent", MULTI_DOMAIN_INTENT: "multi_domain_dispatch",
        IDENTITY_UNRESOLVED: "identity_resolution_response",
    })
    for name, node in {
        "employee_information_agent": tool_calling_agent_node, "leave_agent": leave_agent_node,
        "attendance_agent": attendance_agent_node, "multi_domain_dispatch": multi_domain_dispatch_node,
        "input_rejected_response": input_rejected_response_node, "meta_question_response": meta_question_response_node,
        "identity_resolution_response": identity_resolution_response_node,
    }.items():
        builder.add_node(name, node)
        builder.add_conditional_edges(name, route_after_validation, ["compose_response", "escalate_response"])
    builder.add_edge("compose_response", END)
    builder.add_edge("escalate_response", END)
    return builder.compile(checkpointer=checkpointer)
