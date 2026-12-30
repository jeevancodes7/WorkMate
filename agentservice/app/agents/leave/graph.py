"""The Leave Agent: this domain's prompt, tools and wording on the shared
tool-calling loop (agents/shared/tool_loop.py)."""
from __future__ import annotations

from typing import Optional

from app.agents.leave.agent import (
    MAX_TOOL_CALL_ITERATIONS,
    _TOOL_REGISTRY_DOMAIN,
    _TOOL_SCHEMAS,
    _build_tool_functions,
)
from app.agents.leave.prompts import ZERO_HALLUCINATION_RESPONSE, build_leave_messages
from app.agents.shared.tool_loop import ToolLoopAgent

AGENT = ToolLoopAgent(
    domain=_TOOL_REGISTRY_DOMAIN,
    tool_functions=_build_tool_functions(),
    tool_schemas=_TOOL_SCHEMAS,
    build_messages=build_leave_messages,
    fallback_answer=ZERO_HALLUCINATION_RESPONSE,
    max_iterations=MAX_TOOL_CALL_ITERATIONS,
)


async def run_leave_agent_graph(caller: dict, conversation_window: list[dict], token: Optional[str]) -> tuple[str, list[dict]]:
    return await AGENT.run(caller, conversation_window, token)
