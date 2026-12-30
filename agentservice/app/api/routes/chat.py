"""Main conversational endpoint."""
import logging
from typing import Any, Literal, Optional
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.agents.shared import access
from app.api.dependencies import get_bearer_token
from app.orchestrator.state import new_state
from libs.observability.correlation import set_correlation_id

logger = logging.getLogger("agentservice.api.chat")
router = APIRouter()


class ChatRequest(BaseModel):
    prompt: str
    conversation_id: Optional[str] = Field(default=None, alias="conversationId")
    # Per-request LLM model choice, threaded to the employee agent's tool-calling graph only (see
    # orchestrator/state.py's OrchestratorState and config.py's get_toolcalling_llm_config docstring).
    model_override: Optional[str] = Field(default=None)

    model_config = {"populate_by_name": True}


class ChatResponse(BaseModel):
    conversation_id: str = Field(serialization_alias="conversationId")
    message_id: str = Field(serialization_alias="messageId")
    blocks: list[dict] = []
    provenance: Optional[dict] = None
    agent_source: Optional[str] = Field(default=None, serialization_alias="agentSource")
    clarification: Optional[dict] = None

    model_config = {"populate_by_name": True}


# response_category -> (http_status, frontend ChatErrorCode). Only the
# genuinely-failed cases go here -- A/B/E are always 200 (see chat() below).
_ERROR_STATUS_AND_CODE: dict[str, tuple[int, str]] = {
    "C": (403, "FORBIDDEN"),
    "D": (503, "DATA_UNAVAILABLE"),
}


def _provenance_payload(final_provenance: Optional[dict]) -> Optional[dict]:
    if final_provenance is None:
        return None
    return {
        "source": final_provenance.get("source"),
        "syncedAt": final_provenance.get("synced_at"),
        "stale": final_provenance.get("stale", False),
    }


# state["intent"] -> uiservice's AgentSource (chat.types.ts: 'employee' | 'attendance' | 'leave' | 'unknown').
_INTENT_TO_AGENT_SOURCE = {"employee_information": "employee", "leave": "leave", "attendance": "attendance"}


def _agent_source(intent: Optional[str]) -> str:
    return _INTENT_TO_AGENT_SOURCE.get(intent or "", "unknown")


@router.post("/chat", response_model=ChatResponse, response_model_by_alias=True)
async def chat(payload: ChatRequest, request: Request, token: str = Depends(get_bearer_token)) -> Any:
    compiled = request.app.state.compiled_graph
    conversation_id = payload.conversation_id or str(uuid4())
    message_id = str(uuid4())
    config = {"configurable": {"thread_id": conversation_id, "token": token}}

    # PER-TURN, same reset convention as audit_id below (a checkpointed conversation otherwise carries a
    # PREVIOUS turn's correlation_id forward into this one).
    correlation_id = str(uuid4())
    set_correlation_id(correlation_id)

    # Never trust client-supplied presence/absence of conversation_id to decide new-vs-continuing -- a client
    # could send an arbitrary unseen ID to try to skip identity verification.
    is_new = True
    if payload.conversation_id:
        snapshot = await compiled.aget_state(config)
        is_new = not snapshot.values


    # Who is asking is checked on EVERY turn, never taken from the stored
    # conversation: otherwise anyone holding a conversation ID could read its
    # owner's data. target_employee_no=None always resolves to the caller.
    auth = await access.authorize(None, None, token)
    if auth.get("verification_failed"):
        raise HTTPException(status_code=503, detail="could not check who is asking; please try again")
    if not auth.get("allowed"):
        raise HTTPException(status_code=401, detail="authentication failed")
    claims = auth.get("claims") or {}
    if not is_new and snapshot.values.get("employee_id") != claims.get("employee_id"):
        # 404, not 403: don't confirm that someone else's conversation exists.
        raise HTTPException(status_code=404, detail="conversation not found")

    if is_new:
        state_update = new_state(
            payload.prompt,
            employee_id=claims.get("employee_id"),
            user_role=claims.get("role"),
            department=claims.get("department"),
            cost_centre=claims.get("cost_centre"),
            correlation_id=correlation_id,
            reporting_manager=claims.get("reporting_manager_id"),
            conversation_id=conversation_id,
            model_override=payload.model_override,
        )
    else:
        # audit_id is a PER-TURN concept (one PENDING->COMPLETE audit row per user message), but it lives in
        # checkpointed OrchestratorState because graph nodes have no other way to share it across the multiple
        # nodes one turn touches.
        state_update = {
            "messages": [{"role": "user", "content": payload.prompt}],
            # Role or department may have changed since the last turn.
            "user_role": claims.get("role"),
            "department": claims.get("department"),
            "cost_centre": claims.get("cost_centre"),
            "reporting_manager": claims.get("reporting_manager_id"),
            "raw_prompt": payload.prompt,
            "audit_id": None,
            # Same per-turn reset as audit_id above -- a continuing
            # conversation would otherwise carry the PREVIOUS turn's
            # correlation_id forward via checkpointed state.
            "correlation_id": correlation_id,
            # Per-turn, not per-conversation -- a continuing thread must reflect THIS message's model_override
            # (including switching it back to None), never keep replaying whatever the first turn happened to
            # set.
            "model_override": payload.model_override,
        }

    result = await compiled.ainvoke(state_update, config)

    category = result.get("response_category")
    if category in _ERROR_STATUS_AND_CODE:
        status_code, code = _ERROR_STATUS_AND_CODE[category]
        text = result["messages"][-1]["content"] if result.get("messages") else ""
        raise HTTPException(status_code=status_code, detail={"error": {"code": code, "message": text}})

    if category == "B" and result.get("is_clarification"):
        question = result["messages"][-1]["content"] if result.get("messages") else ""
        return ChatResponse(
            conversation_id=conversation_id, message_id=message_id, blocks=[],
            clarification={"question": question}, agent_source=_agent_source(result.get("intent")),
        )

    # A, E, escalated-B, or anything unmapped: a normal informational response.
    if category == "A":
        blocks = result.get("final_blocks")
        if not blocks:
            text = result["messages"][-1]["content"] if result.get("messages") else ""
            blocks = [{"type": "text", "content": text}] if text else []
        provenance = _provenance_payload(result.get("final_provenance"))
    else:
        text = result["messages"][-1]["content"] if result.get("messages") else ""
        blocks = [{"type": "text", "content": text}]
        provenance = None

    return ChatResponse(
        conversation_id=conversation_id, message_id=message_id,
        blocks=blocks, provenance=provenance, agent_source=_agent_source(result.get("intent")),
    )


class FeedbackRequest(BaseModel):
    message_id: str = Field(alias="messageId")
    rating: Literal["helpful", "not_helpful"]

    model_config = {"populate_by_name": True}


@router.post("/feedback", status_code=204)
async def feedback(payload: FeedbackRequest, token: str = Depends(get_bearer_token)) -> Response:
    """Was entirely missing before -- uiservice's sendFeedback() (api.ts) has been POSTing here since it was
    built, 404ing every time, silently."""
    logger.info(
        "message feedback received",
        extra={"message_id": payload.message_id, "rating": payload.rating},
    )
    return Response(status_code=204)
