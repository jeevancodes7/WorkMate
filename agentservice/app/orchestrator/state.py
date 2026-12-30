"""LangGraph state schema — checkpointed in PostgreSQL for multi-turn memory
(SAD §6.4)."""
from __future__ import annotations

import operator
from typing import Annotated, Literal, Optional, TypedDict


class ChatMessage(TypedDict):
    role: Literal["user", "assistant"]
    content: str


class OrchestratorState(TypedDict):
    messages: Annotated[list[ChatMessage], operator.add]
    intent: str
    # Identity fields carried from the verified JWT (Employee Info Agent Step 1) — never from conversation text.
    user_id: Optional[str]
    employee_id: Optional[str]
    user_role: Optional[str]
    department: Optional[str]
    business_unit: Optional[str]
    cost_centre: Optional[str]
    reporting_manager: Optional[str]
    conversation_id: Optional[str]
    session_id: Optional[str]
    correlation_id: Optional[str]
    raw_prompt: Optional[str]
    audit_id: Optional[int]

    # Per-request LLM model choice (chat.py's ChatRequest.model_override), threaded to the employee agent's
    # tool-calling graph only (see tool_calling_agent_node/run_employee_agent_graph/config.py's
    # get_toolcalling_llm_config docstring).
    model_override: Optional[str]

    # Set by graph.py's input_guard_node (SAD Section 7's pre-Supervisor "Input handling" control).
    input_guard_flagged: Optional[bool]
    input_guard_reason: Optional[str]

    # Transient, single-turn-scoped fields carrying a candidate Category-A draft through the output_guard
    # validation/retry cycle.
    pending_response_text: Optional[str]
    pending_last_synced_at: Optional[str]
    pending_target_employee_no: Optional[str]
    # The LLM-authored intro sentence, kept separate from pending_response_text
    # (which is always the COMBINED intro+table markdown string, for
    # output_guard) so the HTTP layer can render it as its own TextBlock.
    pending_intro_text: Optional[str]
    # Structured-block counterpart to the markdown table (render_profile_blocks()),
    # for the HTTP layer's uiservice contract. Doesn't change on regenerate --
    # only the intro is ever regenerated, never the table/blocks.
    pending_response_blocks: Optional[list[dict]]


    # Set by every terminal path (agent.py's _terminal_message()/ _clarify_or_escalate(), graph.py's
    # compose_response()/escalate_response()) so the HTTP layer.
    response_category: Optional[Literal["A", "B", "C", "D", "E"]]
    is_clarification: Optional[bool]

    # Final, non-pending outcome for a Category-A response -- unlike the pending_* fields above, these SURVIVE
    # _clear_pending().
    final_blocks: Optional[list[dict]]
    final_provenance: Optional[dict]

    # Every {tool, arguments, result} from this turn's domain agent's own LangGraph tool-calling workflow.
    tool_call_results: Optional[list[dict]]

    # Set by supervisor_node, every turn, to router.py's decompose_intents() result whenever it resolves to MORE
    # THAN ONE sub-request -- None for a single-domain turn.
    intent_decomposition: Optional[list[dict]]

    # Centralized employee-identity resolution -- set by graph.py's resolve_identities_node, read by
    # leave_agent_node/ attendance_agent_node/multi_domain_dispatch_node's _run_one_domain.
    resolved_employee_nos: Optional[dict[str, str]]
    # "ok" (default/no-op case, or every named target resolved cleanly) vs.
    identity_resolution_status: Optional[Literal["ok", "ambiguous", "not_found", "unavailable"]]
    # The specific, honest clarification/not-found/unavailable message for the ambiguous/not_found/unavailable
    # case above -- identity_resolution_ response_node reads this directly into `messages`, never a generic
    # fixed string.
    identity_resolution_message: Optional[str]

    # The most recently named (by NAME, never a resolved ID -- nothing about authorization is ever cached across
    # turns) non-self employee this conversation has asked about, e.g.
    last_named_employee_hint: Optional[str]


def new_state(
    user_message: str,
    *,
    user_id: Optional[str] = None,
    employee_id: Optional[str] = None,
    user_role: Optional[str] = None,
    department: Optional[str] = None,
    business_unit: Optional[str] = None,
    cost_centre: Optional[str] = None,
    reporting_manager: Optional[str] = None,
    conversation_id: Optional[str] = None,
    session_id: Optional[str] = None,
    correlation_id: Optional[str] = None,
    audit_id: Optional[int] = None,
    model_override: Optional[str] = None,
) -> OrchestratorState:
    """Initial state for a fresh invocation — one user message, no intent classified yet."""
    return {
        "messages": [{"role": "user", "content": user_message}],
        "intent": "",
        "user_id": user_id,
        # Normalized to uppercase here, once, at the single entry point for this field -- the real stored format
        # is uppercase (per SCHEMA_MAPPING.md), and downstream code assumes it.
        "employee_id": employee_id.upper() if employee_id else employee_id,
        "user_role": user_role,
        "department": department,
        "business_unit": business_unit,
        "cost_centre": cost_centre,
        "reporting_manager": reporting_manager,
        "conversation_id": conversation_id,
        "session_id": session_id,
        "correlation_id": correlation_id,
        "raw_prompt": user_message,
        "audit_id": audit_id,
        "model_override": model_override,
        "input_guard_flagged": None,
        "input_guard_reason": None,
        "pending_response_text": None,
        "pending_last_synced_at": None,
        "pending_target_employee_no": None,
        "pending_intro_text": None,
        "pending_response_blocks": None,
        "response_category": None,
        "is_clarification": None,
        "final_blocks": None,
        "final_provenance": None,
        "tool_call_results": None,
        "intent_decomposition": None,
        "resolved_employee_nos": None,
        "identity_resolution_status": None,
        "identity_resolution_message": None,
        "last_named_employee_hint": None,
    }


def caller_of(state: OrchestratorState) -> dict:
    """Who is asking, as the agents and access checks expect it."""
    return {"employee_id": state.get("employee_id"), "role": state.get("user_role"), "department": state.get("department")}
