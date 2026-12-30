"""The tool-calling loop behind all three agents: ask the LLM, run the tools it picked, show it the results,
repeat until it answers."""
from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import time
from typing import Any, Callable, Optional, TypedDict

import httpx
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.agents.shared.access import prefetch_hierarchy, reset_hierarchy_cache
from app.agents.shared.quick_answers import quick_answer
from app.config import LLM_TURN_BUDGET_SECONDS, get_toolcalling_llm_config
from app.llm_client import llm_client
from app.tool_registry import get_tools_for_domain
from libs.resilience.circuit_breaker import CircuitOpenError
from libs.resilience.llm_circuit_breaker import llm_circuit_breaker

logger = logging.getLogger("agentservice.agents.tool_loop")

# Worth retrying: the gateway is briefly unwell. Any other 4xx is raised at once.
_RETRYABLE_TRANSPORT_ERRORS = (
    httpx.RemoteProtocolError, httpx.ConnectError, httpx.ReadTimeout,
    httpx.ConnectTimeout, httpx.WriteTimeout, httpx.PoolTimeout,
)
_RETRYABLE_HTTP_STATUS_CODES = {429, 500, 502, 503, 504}
_MAX_LLM_CALL_ATTEMPTS = 3
_LLM_RETRY_BACKOFF_SECONDS = 0.5  # doubled per retry: 0.5s, then 1.0s
_LLM_HTTP_TIMEOUT = httpx.Timeout(connect=10.0, read=30.0, write=10.0, pool=10.0)
_MIN_LLM_ATTEMPT_BUDGET_SECONDS = 1.0


class ToolLoopState(TypedDict):
    conversation_window: list[dict]
    messages: list[dict]
    caller: dict
    token: Optional[str]
    iterations: int
    tool_results: list[dict]
    pending_tool_results: list[dict]
    final_answer: Optional[str]
    llm_turn_deadline: float  # time.monotonic(), set once per turn
    model_override: Optional[str]
    retrieval_cache: dict[tuple, dict]  # results of cacheable tools, for this turn only


def _arguments(call: dict) -> dict:
    try:
        return json.loads(call["function"].get("arguments") or "{}")
    except (json.JSONDecodeError, TypeError):
        return {}


def _freeze(value: Any) -> Any:
    """A hashable copy of a tool's arguments, to use as a cache key."""
    if isinstance(value, dict):
        return tuple(sorted((k, _freeze(v)) for k, v in value.items()))
    return tuple(_freeze(v) for v in value) if isinstance(value, list) else value


_LEAKED_REASONING = re.compile(
    r"<\|?channel\|?>|<\|?message\|?>|</?thought>|</?think>|</?reasoning>|</?analysis>|</?scratchpad>", re.IGNORECASE)


def strip_leaked_reasoning(content: str) -> str:
    """Some models leave their private reasoning, ended by a marker, in front of
    the answer. Keeps only what follows the last marker."""
    markers = list(_LEAKED_REASONING.finditer(content or ""))
    return (content[markers[-1].end():].strip() or content) if markers else content


def _bounded_timeout(remaining: float) -> httpx.Timeout:
    limits = _LLM_HTTP_TIMEOUT
    return httpx.Timeout(connect=min(limits.connect, remaining), read=min(limits.read, remaining),
                         write=min(limits.write, remaining), pool=min(limits.pool, remaining))


class ToolLoopAgent:
    _LLM_CLIENT_LIMITS = httpx.Limits(max_connections=20, max_keepalive_connections=20)
    get_toolcalling_llm_config = staticmethod(get_toolcalling_llm_config)

    def __init__(
        self, *, domain: str, tool_functions: dict[str, Callable], tool_schemas: list[dict],
        build_messages: Callable[[dict, list[dict]], list[dict]], fallback_answer: str, max_iterations: int,
        excluded_tools: frozenset[str] = frozenset(), cacheable_tools: frozenset[str] = frozenset(),
        refuse: Callable[[str], Optional[str]] = lambda question: None, prefetch_managers: bool = True,
    ) -> None:
        self.domain, self._build_messages = domain, build_messages
        self._fallback_answer, self._max_iterations = fallback_answer, max_iterations
        self._cacheable_tools, self._refuse, self._prefetch_managers = cacheable_tools, refuse, prefetch_managers
        self._ENABLED_TOOLS = {n: auth for n, auth in get_tools_for_domain(domain).items() if n not in excluded_tools}
        self._TOOL_DISPATCH = {n: fn for n, fn in tool_functions.items() if n in self._ENABLED_TOOLS}
        self._AUTH_REQUIRED = {n for n, needs_auth in self._ENABLED_TOOLS.items() if needs_auth}
        self._ENABLED_TOOL_SCHEMAS = [s for s in tool_schemas if s["function"]["name"] in self._ENABLED_TOOLS]
        self._http_client: Optional[httpx.AsyncClient] = None
        self._http_client_lock = asyncio.Lock()
        self._graph = self._build_graph()

    # --- LLM ---------------------------------------------------------------

    async def _get_http_client(self) -> httpx.AsyncClient:
        async with self._http_client_lock:
            if self._http_client is None:
                self._http_client = llm_client(
                    self.get_toolcalling_llm_config(), limits=self._LLM_CLIENT_LIMITS)
        return self._http_client

    async def close_http_client(self) -> None:
        async with self._http_client_lock:
            if self._http_client is not None:
                await self._http_client.aclose()
                self._http_client = None

    async def _call_llm(self, messages: list[dict], turn_deadline: float, model_override: Optional[str] = None) -> dict:
        """One LLM reply, retried with backoff while the turn's deadline allows.
        On failure returns {"_llm_call_failed": True}, never an empty reply."""
        config = self.get_toolcalling_llm_config(model_override=model_override)
        client = await self._get_http_client()
        failure = "unknown"
        for attempt in range(1, _MAX_LLM_CALL_ATTEMPTS + 1):
            try:
                await llm_circuit_breaker.before_call()
            except CircuitOpenError:
                failure = "circuit_open"
                break
            if attempt > 1:
                backoff = _LLM_RETRY_BACKOFF_SECONDS * 2 ** (attempt - 2) + random.uniform(0, 0.25)
                await asyncio.sleep(max(0.0, min(backoff, turn_deadline - time.monotonic())))
            remaining = turn_deadline - time.monotonic()
            if remaining < _MIN_LLM_ATTEMPT_BUDGET_SECONDS:
                failure = "turn_budget_exhausted"
                break

            started = time.monotonic()
            log = {"domain": self.domain, "dependency": "llm_gateway", "attempt": attempt}
            try:
                response = await client.post(
                    "/chat/completions",
                    json={"model": config["model"], "messages": messages, "tools": self._ENABLED_TOOL_SCHEMAS,
                          "tool_choice": "auto"},
                    headers={"Authorization": f"Bearer {config['api_key']}"}, timeout=_bounded_timeout(remaining),
                )
            except _RETRYABLE_TRANSPORT_ERRORS as exc:
                failure = f"transport:{type(exc).__name__}"
            else:
                if response.status_code in _RETRYABLE_HTTP_STATUS_CODES:
                    failure = f"http_{response.status_code}"
                else:
                    response.raise_for_status()
                    message = response.json()["choices"][0]["message"]
                    if message.get("tool_calls") or message.get("content"):
                        await llm_circuit_breaker.record_success()
                        logger.info("LLM call completed",
                                    extra={**log, "duration_ms": round((time.monotonic() - started) * 1000, 1)})
                        return message
                    failure = "empty_completion"
            await llm_circuit_breaker.record_failure()
            logger.warning("LLM call failed (%s), attempt %d/%d", failure, attempt, _MAX_LLM_CALL_ATTEMPTS,
                           extra={**log, "circuit_state": llm_circuit_breaker.state.value})
        logger.error("no usable LLM reply (last failure: %s)", failure, extra={"domain": self.domain})
        return {"content": None, "tool_calls": None, "_llm_call_failed": True}

    # --- Steps -------------------------------------------------------------

    async def extract_entity(self, state: ToolLoopState) -> dict:
        return {"messages": self._build_messages(state["caller"], state["conversation_window"])}

    async def think(self, state: ToolLoopState) -> dict:
        iterations = state["iterations"] + 1
        if state["llm_turn_deadline"] - time.monotonic() < _MIN_LLM_ATTEMPT_BUDGET_SECONDS:
            logger.warning("LLM turn budget exhausted", extra={"domain": self.domain})
            return {"iterations": iterations, "final_answer": self._fallback_answer}
        message = await self._call_llm(state["messages"], state["llm_turn_deadline"], state.get("model_override"))
        update: dict = {"messages": state["messages"] + [message], "iterations": iterations}
        if message.get("_llm_call_failed"):
            update["final_answer"] = self._fallback_answer
        return update

    async def _dispatch_call(self, call: dict, state: ToolLoopState) -> dict:
        name, arguments = call["function"]["name"], _arguments(call)
        function = self._TOOL_DISPATCH.get(name)
        # The same question asked twice in a turn is answered from the first
        # result. Errors are never kept, so a retry really retries.
        cache = state.get("retrieval_cache") if name in self._cacheable_tools else None
        key = (name, _freeze(arguments))
        if cache is not None and key in cache:
            result: Any = cache[key]
        elif function is None:
            result = {"error": f"unknown tool: {name}"}
        else:
            # Identity always comes from the verified caller, never from the LLM.
            identity = {"caller": state["caller"], "token": state["token"]} if name in self._AUTH_REQUIRED else {}
            try:
                result = function(**{**arguments, **identity})
                if hasattr(result, "__await__"):
                    result = await result
                if cache is not None and isinstance(result, dict) and "error" not in result:
                    cache[key] = result
            except Exception as exc:
                logger.warning("tool call %s failed", name, exc_info=True)
                result = {"error": str(exc)}
        return {"call_id": call.get("id", ""), "name": name, "arguments": arguments, "result": result}

    async def action_tool(self, state: ToolLoopState) -> dict:
        calls = state["messages"][-1].get("tool_calls") or []
        # Look up each named employee's managers once, not once per call.
        targets = [t for t in (_arguments(c).get("employee_no") for c in calls) if t]
        if targets and self._prefetch_managers:
            await prefetch_hierarchy(state["caller"], state["token"], targets)
        return {"pending_tool_results": list(await asyncio.gather(*(self._dispatch_call(c, state) for c in calls)))}

    def _for_llm(self, result: Any) -> str:
        text, longest = json.dumps(result), self.get_toolcalling_llm_config().get("max_result_chars")
        if not longest or len(text) <= longest:
            return text
        return json.dumps({"error": (
            "This result is too long to read. For figures, call analyze_hr_data, which returns only the totals you ask "
            "for. For a list, ask for fewer rows or fields, or tell the user to narrow the question.")})

    async def observe_result(self, state: ToolLoopState) -> dict:
        pending = state.get("pending_tool_results") or []
        return {
            "messages": state["messages"] + [
                {"role": "tool", "tool_call_id": p["call_id"], "content": self._for_llm(p["result"])} for p in pending],
            "tool_results": state["tool_results"] + [
                {"tool": p["name"], "arguments": p["arguments"], "result": p["result"]} for p in pending],
            "pending_tool_results": [],
        }

    def route_after_observe(self, state: ToolLoopState) -> str:
        return "budget_exhausted" if state["iterations"] >= self._max_iterations else "think"

    def budget_exhausted(self, state: ToolLoopState) -> dict:
        logger.warning("no answer within %d steps", self._max_iterations, extra={"domain": self.domain})
        return {"final_answer": self._fallback_answer}

    def compose_response(self, state: ToolLoopState) -> dict:
        if state.get("final_answer") is not None:
            return {}
        return {"final_answer": strip_leaked_reasoning(state["messages"][-1].get("content") or "")}

    def _build_graph(self) -> CompiledStateGraph:
        builder = StateGraph(ToolLoopState)
        for step in ("extract_entity", "think", "action_tool", "observe_result", "budget_exhausted", "compose_response"):
            builder.add_node(step, getattr(self, step))
        builder.add_edge(START, "extract_entity")
        builder.add_edge("extract_entity", "think")
        builder.add_conditional_edges(
            "think", lambda s: "action_tool" if s["messages"][-1].get("tool_calls") and s.get("final_answer") is None
            else "compose_response", ["action_tool", "compose_response"])
        builder.add_edge("action_tool", "observe_result")
        builder.add_conditional_edges(
            "observe_result", self.route_after_observe,
            ["budget_exhausted", "think"])
        builder.add_edge("budget_exhausted", "compose_response")
        builder.add_edge("compose_response", END)
        return builder.compile()

    async def run(
        self, caller: dict, conversation_window: list[dict], token: Optional[str], model_override: Optional[str] = None,
    ) -> tuple[str, list[dict]]:
        """Returns (answer, every tool result behind it)."""
        reset_hierarchy_cache()
        question = next((m["content"] for m in reversed(conversation_window) if m.get("role") == "user"), "")
        refusal = self._refuse(question)
        if refusal is not None:
            return refusal, []
        quick = await quick_answer(caller, conversation_window, token)
        if quick is not None:
            return quick
        result = await self._graph.ainvoke({
            "conversation_window": conversation_window, "messages": [], "caller": caller, "token": token,
            "iterations": 0, "tool_results": [], "pending_tool_results": [], "final_answer": None,
            "llm_turn_deadline": time.monotonic() + LLM_TURN_BUDGET_SECONDS,
            "model_override": model_override, "retrieval_cache": {},
        })
        return result["final_answer"] or "", result["tool_results"]
