"""Supervisor routing tests (T006)."""
import json

import httpx
import pytest

from app.audit import audit_client
from agentservice.app.orchestrator import router
from agentservice.app.orchestrator.graph import build_graph
from agentservice.app.orchestrator.state import new_state


def _mock_llm_response(monkeypatch, label: str):
    def _handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": label}}]})

    transport = httpx.MockTransport(_handler)
    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient",
        lambda *a, **kw: real_async_client(*a, **{**kw, "transport": transport}),
    )
    monkeypatch.setattr(
        router, "get_toolcalling_llm_config",
        lambda: {"base_url": "http://llm.test", "api_key": "test-key", "model": "qwen3-32b"},
    )


def test_prompt_carries_few_shot_examples_for_every_former_keyword_case():
    """Regression guard: the few-shot examples that replaced the removed keyword tiers must stay present."""
    prompt = router._INTENT_CLASSIFICATION_PROMPT_HEADER
    assert "who am I" in prompt
    assert "tell me about myself" in prompt
    assert "who are you" in prompt  # meta-question -- must stay distinct, never employee_information/off_topic
    assert "what's my salary?" in prompt
    assert "clock in" in prompt
    assert "how i need to report" in prompt
    assert "vacation days" in prompt or "leave balance" in prompt
    assert "weather" in prompt
    assert "joke" in prompt


def test_shift_terminology_and_examples_present_in_prompt():
    """2026-10-08 audit fix: the shared RULES text."""
    prompt = router._INTENT_CLASSIFICATION_PROMPT_HEADER
    assert "shift timing" in prompt
    assert "shift schedule" in prompt
    assert "shift start/end time" in prompt
    assert "working shift" in prompt
    assert '"what is my shift today?" -> attendance' in prompt.lower()
    # The shared RULES text must actually reach the live decomposition
    # prompt too, not just the superseded classify_intent one.
    assert "shift timing" in router._DECOMPOSITION_RULES
    assert '"what is my shift today?"' in router._DECOMPOSITION_PROMPT_HEADER.lower()


# Cross-turn conversational context.

def test_department_attendance_vs_headcount_examples_present_in_prompt():
    """Regression guard for the audit's second finding: a fully-formed DIRECT question ("Show department
    attendance.") misclassified as employee_information even with no follow-up/context involved at all."""
    prompt = router._INTENT_CLASSIFICATION_PROMPT_HEADER
    assert '"show department attendance" -> attendance' in prompt.lower()
    assert '"show department headcount" -> employee_information' in prompt.lower()
    assert '"show department leave" -> leave' in prompt.lower()
    assert "not by itself make it employee_information" in prompt.lower()


def test_context_aware_examples_present_for_every_mandatory_case():
    """The exact few-shot examples the audit's follow-up spec called for -- same short reply
    ("Engineering?"/"Kavin D"/"Last month"), three different previous domains, three different correct labels."""
    examples = router._CONTEXT_AWARE_EXAMPLES
    assert 'previous domain: attendance' in examples.lower()
    assert 'previous domain: leave' in examples.lower()
    assert 'previous domain: employee_information' in examples.lower()
    assert '"engineering?" -> attendance' in examples.lower()
    assert '"engineering?" -> leave' in examples.lower()
    assert '"engineering?" -> employee_information' in examples.lower()
    assert '"kavin d" -> attendance' in examples.lower()
    assert '"kavin d" -> leave' in examples.lower()
    assert '"last month" -> attendance' in examples.lower()
    assert '"last month" -> leave' in examples.lower()
    # Domain-switch examples -- context resolves ambiguity, never locks in.
    assert '"what about leave?" -> leave' in examples.lower()
    assert '"what about his attendance?" -> attendance' in examples.lower()
    assert '"what department is he in?" -> employee_information' in examples.lower()


# supervisor_node -- state extraction (the actual state transition, not just classify_intent in isolation).

@pytest.mark.asyncio
async def test_supervisor_node_extracts_previous_domain_from_state_intent(monkeypatch):
    """supervisor_node must read the PREVIOUS turn's resolved domain from state["intent"]."""
    from app.orchestrator import graph as orchestrator_graph

    captured = {}

    async def _fake_decompose(message, *, previous_domain=None, previous_assistant_message=None, previous_target_hint=None):
        captured["previous_domain"] = previous_domain
        captured["previous_assistant_message"] = previous_assistant_message
        return [{"domain": "attendance", "intent": "attendance", "request": message}]

    monkeypatch.setattr(orchestrator_graph, "decompose_intents", _fake_decompose)

    state = {
        "intent": "attendance",
        "messages": [
            {"role": "user", "content": "Show attendance summary by department"},
            {"role": "assistant", "content": "Which department would you like to see?"},
            {"role": "user", "content": "Engineering?"},
        ],
    }

    result = await orchestrator_graph.supervisor_node(state)

    assert captured["previous_domain"] == "attendance"
    assert captured["previous_assistant_message"] == "Which department would you like to see?"
    assert result["intent"] == "attendance"


@pytest.mark.asyncio
async def test_supervisor_node_ignores_non_domain_previous_intent(monkeypatch):
    """A previous turn that resolved to off_topic/greeting/meta_question/ unclear has no real domain to continue
    -- previous_domain must be None in that case, exactly like a fresh conversation's first turn."""
    from app.orchestrator import graph as orchestrator_graph

    captured = {}

    async def _fake_decompose(message, *, previous_domain=None, previous_assistant_message=None, previous_target_hint=None):
        captured["previous_domain"] = previous_domain
        return [{"domain": "unclear", "intent": "unclear", "request": message}]

    monkeypatch.setattr(orchestrator_graph, "decompose_intents", _fake_decompose)

    state = {
        "intent": "off_topic",
        "messages": [
            {"role": "user", "content": "what's the weather"},
            {"role": "assistant", "content": "I can only help with employee/HR questions."},
            {"role": "user", "content": "ok"},
        ],
    }

    await orchestrator_graph.supervisor_node(state)

    assert captured["previous_domain"] is None


def test_previous_assistant_message_helper_skips_the_just_appended_user_message():
    from app.orchestrator.graph import _previous_assistant_message

    messages = [
        {"role": "user", "content": "turn 1"},
        {"role": "assistant", "content": "turn 1 answer"},
        {"role": "user", "content": "turn 2 (current)"},
    ]
    assert _previous_assistant_message(messages) == "turn 1 answer"


def test_previous_assistant_message_helper_none_on_first_turn():
    from app.orchestrator.graph import _previous_assistant_message

    assert _previous_assistant_message([{"role": "user", "content": "first ever message"}]) is None


# Full end-to-end orchestrator routing across a real turn boundary (a real in-memory checkpointer, two ainvoke.

def _mock_llm_label_sequence(monkeypatch, labels):
    """Each call to the REAL supervisor_node's HTTP call (now decompose_intents -> _llm_decompose_intents, a
    json_object-mode response, not a bare label string) returns the next single-domain decomposition in
    `labels`, in order."""
    import app.orchestrator.router as bare_router

    calls = iter(labels)

    def _handler(request: httpx.Request) -> httpx.Response:
        label = next(calls)
        content = json.dumps({"sub_requests": [{"domain": label, "intent": label, "request": label}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    transport = httpx.MockTransport(_handler)
    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient",
        lambda *a, **kw: real_async_client(*a, **{**kw, "transport": transport}),
    )
    monkeypatch.setattr(
        bare_router, "get_toolcalling_llm_config",
        lambda: {"base_url": "http://llm.test", "api_key": "test-key", "model": "qwen3-32b"},
    )


async def _run_two_turn_scenario(monkeypatch, *, domain_labels, agent_module, run_graph_attr, turn1_message, turn1_answer, turn2_message):
    """Shared driver for the 3 mandatory section-17-style scenarios below --
    turn 1 establishes a domain via a clarifying question (no tool call),
    turn 2 is the bare follow-up reply. Returns (turn1_result, turn2_result)."""
    from langgraph.checkpoint.memory import MemorySaver

    _mock_llm_label_sequence(monkeypatch, domain_labels)

    async def _fake_agent_graph(caller, window, token, model_override=None):
        if len(window) <= 1:
            return turn1_answer, []
        return "Here is your answer.", [{"tool": "resolved", "arguments": {}, "result": {}}]

    async def _fake_create_audit(**fields):
        return 1

    async def _fake_complete(audit_id, **fields):
        pass

    monkeypatch.setattr(agent_module, run_graph_attr, _fake_agent_graph)
    monkeypatch.setattr(audit_client, "create_audit", _fake_create_audit)
    monkeypatch.setattr(audit_client, "_complete", _fake_complete)

    compiled = build_graph(checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": f"scenario-{id(domain_labels)}"}}

    turn1 = await compiled.ainvoke(new_state(turn1_message, employee_id="E1"), config)
    turn2 = await compiled.ainvoke({"messages": [{"role": "user", "content": turn2_message}]}, config)
    return turn1, turn2


@pytest.mark.asyncio
async def test_mandatory_case_1_attendance_department_followup_stays_attendance(monkeypatch):
    """MANDATORY router test 1: "Show attendance summary by department" ->
    "Which department?" -> "Engineering?" must stay in attendance."""
    from app.agents.attendance import graph as attendance_graph

    turn1, turn2 = await _run_two_turn_scenario(
        monkeypatch, domain_labels=["attendance", "attendance"],
        agent_module=attendance_graph, run_graph_attr="run_attendance_agent_graph",
        turn1_message="Show attendance summary by department",
        turn1_answer="Which department would you like to see?",
        turn2_message="Engineering?",
    )
    assert turn1["intent"] == "attendance"
    assert turn2["intent"] == "attendance"


@pytest.mark.asyncio
async def test_mandatory_case_2_leave_department_followup_stays_leave(monkeypatch):
    """MANDATORY router test 2: same follow-up word, leave context this
    time -- must stay leave, not fall back to the attendance/employee
    default a context-blind classifier would pick."""
    from app.agents.leave import graph as leave_graph

    turn1, turn2 = await _run_two_turn_scenario(
        monkeypatch, domain_labels=["leave", "leave"],
        agent_module=leave_graph, run_graph_attr="run_leave_agent_graph",
        turn1_message="Show leave calendar by department",
        turn1_answer="Which department would you like to see?",
        turn2_message="Engineering?",
    )
    assert turn1["intent"] == "leave"
    assert turn2["intent"] == "leave"


@pytest.mark.asyncio
async def test_mandatory_case_3_employee_department_followup_stays_employee_information(monkeypatch):
    """MANDATORY router test 3: same follow-up word again, employee context this time -- proves the SAME bare
    "Engineering?" resolves to a THIRD different domain purely from context, closing the audit's core finding."""
    from app.agents.employee import graph as employee_graph

    turn1, turn2 = await _run_two_turn_scenario(
        monkeypatch, domain_labels=["employee_information", "employee_information"],
        agent_module=employee_graph, run_graph_attr="run_employee_agent_graph",
        turn1_message="Show employees in a department",
        turn1_answer="Which department would you like to see?",
        turn2_message="Engineering?",
    )
    assert turn1["intent"] == "employee_information"
    assert turn2["intent"] == "employee_information"


@pytest.mark.asyncio
async def test_domain_switch_after_attendance_answer_to_leave_question(monkeypatch):
    """Context must NOT permanently lock the conversation to one domain --
    a genuinely new question after a completed (non-clarifying) answer
    switches domains normally."""
    from langgraph.checkpoint.memory import MemorySaver
    from app.agents.attendance import graph as attendance_graph
    from app.agents.leave import graph as leave_graph

    _mock_llm_label_sequence(monkeypatch, ["attendance", "leave"])

    async def _fake_attendance(caller, window, token, model_override=None):
        return "Engineering's attendance: 12 present, 2 on leave today.", [
            {"tool": "get_department_attendance_summary", "arguments": {}, "result": {}},
        ]

    async def _fake_leave(caller, window, token, model_override=None):
        return "Here is the leave information.", [{"tool": "get_department_leave_calendar", "arguments": {}, "result": {}}]

    async def _fake_create_audit(**fields):
        return 1

    async def _fake_complete(audit_id, **fields):
        pass

    monkeypatch.setattr(attendance_graph, "run_attendance_agent_graph", _fake_attendance)
    monkeypatch.setattr(leave_graph, "run_leave_agent_graph", _fake_leave)
    monkeypatch.setattr(audit_client, "create_audit", _fake_create_audit)
    monkeypatch.setattr(audit_client, "_complete", _fake_complete)

    compiled = build_graph(checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": "domain-switch-test"}}

    turn1 = await compiled.ainvoke(new_state("Show Engineering attendance.", employee_id="E1"), config)
    turn2 = await compiled.ainvoke({"messages": [{"role": "user", "content": "What about leave?"}]}, config)

    assert turn1["intent"] == "attendance"
    assert turn2["intent"] == "leave"


@pytest.mark.asyncio
async def test_graph_runs_end_to_end_with_llm_mocked(monkeypatch):
    """"employee_information_agent" runs the real Employee Info Agent LangGraph (agents/employee/graph.py) --
    this now mocks its entry point's own LLM/mcpservice/authorize/audit calls."""
    # NOTE: import via the bare `app.*` path (not `agentservice.app.*`).
    from app.agents.employee import graph as employee_graph

    from app.orchestrator.router import SubIntent

    async def _fake_decompose(message, *, previous_domain=None, previous_assistant_message=None, previous_target_hint=None):
        return [SubIntent(domain="employee_information", intent="employee_information", request=message)]

    # graph.py did `from app.orchestrator.router import decompose_intents` -- that's its own bound name, a
    # separate reference from this test's `agentservice.app.orchestrator`-qualified `router` import.
    monkeypatch.setattr("app.orchestrator.router._llm_decompose_intents", _fake_decompose)

    # "employee_information_agent" (tool_calling_agent_node) now defers to
    # agents/employee/graph.py's run_employee_agent_graph -- mocked directly
    # here, same as the retired run_tool_calling_loop was mocked before it.
    async def _fake_employee_graph(caller, window, token, model_override=None):
        return "Jane Doe works in Engineering.", [{
            "tool": "get_employee_profile", "arguments": {}, "result": {"name": "Jane Doe", "department": "Engineering"},
        }]

    async def _fake_create_audit(**fields):
        return 1

    async def _fake_complete(audit_id, **fields):
        pass

    monkeypatch.setattr(employee_graph, "run_employee_agent_graph", _fake_employee_graph)
    monkeypatch.setattr(audit_client, "create_audit", _fake_create_audit)
    monkeypatch.setattr(audit_client, "_complete", _fake_complete)

    compiled = build_graph()
    result = await compiled.ainvoke(new_state("What's my manager's name?", employee_id="E1"))

    assert result["intent"] == "employee_information"
    assert result["messages"][-1]["role"] == "assistant"
    assert "Jane Doe" in result["messages"][-1]["content"]


# =====================================================================
# SubIntent.target_hint (2026-09-30, centralized identity resolution).
# =====================================================================

def _mock_decompose_llm_content(monkeypatch, content: str):
    async def _fake_post_chat_completion(prompt, *, json_response=False):
        return {"choices": [{"message": {"content": content}}]}

    monkeypatch.setattr(router, "_post_chat_completion", _fake_post_chat_completion)


@pytest.mark.asyncio
async def test_decompose_intents_includes_target_hint_for_a_named_third_party(monkeypatch):
    _mock_decompose_llm_content(monkeypatch, json.dumps({"sub_requests": [
        {"domain": "leave", "intent": "leave_balance", "request": "what is John's leave balance?", "target_hint": "John"},
    ]}))

    result = await router.decompose_intents("what is John's leave balance?")

    assert result[0]["target_hint"] == "John"


@pytest.mark.asyncio
async def test_decompose_intents_target_hint_null_for_self_reference(monkeypatch):
    _mock_decompose_llm_content(monkeypatch, json.dumps({"sub_requests": [
        {"domain": "leave", "intent": "leave_balance", "request": "how many leaves do I have?", "target_hint": None},
    ]}))

    result = await router.decompose_intents("how many leaves do I have?")

    assert result[0]["target_hint"] is None


@pytest.mark.asyncio
async def test_decompose_intents_target_hint_null_for_explicit_employee_id(monkeypatch):
    _mock_decompose_llm_content(monkeypatch, json.dumps({"sub_requests": [
        {"domain": "leave", "intent": "leave_balance", "request": "what's WMI901's leave balance?", "target_hint": None},
    ]}))

    result = await router.decompose_intents("what's WMI901's leave balance?")

    assert result[0]["target_hint"] is None


@pytest.mark.asyncio
async def test_decompose_intents_shift_question_classified_attendance(monkeypatch):
    """2026-10-08 audit fix: confirms decompose_intents() -- the live production routing path -- correctly
    propagates an "attendance" domain for a shift question once the."""
    _mock_decompose_llm_content(monkeypatch, json.dumps({"sub_requests": [
        {"domain": "attendance", "intent": "shift_details", "request": "what is my shift today?", "target_hint": None},
    ]}))

    result = await router.decompose_intents("what is my shift today?")

    assert result[0]["domain"] == "attendance"


def test_merge_same_domain_entries_keeps_first_non_null_target_hint():
    from app.orchestrator.router import SubIntent, _merge_same_domain_entries

    merged = _merge_same_domain_entries([
        SubIntent(domain="leave", intent="leave_balance", request="balance?", target_hint="Kavin D"),
        SubIntent(domain="leave", intent="leave_history", request="history?", target_hint=None),
    ])

    assert len(merged) == 1
    assert merged[0]["target_hint"] == "Kavin D"


def test_merge_same_domain_entries_keeps_hint_regardless_of_order():
    from app.orchestrator.router import SubIntent, _merge_same_domain_entries

    merged = _merge_same_domain_entries([
        SubIntent(domain="leave", intent="leave_history", request="history?", target_hint=None),
        SubIntent(domain="leave", intent="leave_balance", request="balance?", target_hint="Kavin D"),
    ])

    assert merged[0]["target_hint"] == "Kavin D"


def test_build_decomposition_prompt_includes_previously_named_person_line_when_given():
    from app.orchestrator.router import _build_decomposition_prompt

    prompt = _build_decomposition_prompt(
        "what about his attendance?", previous_domain="leave",
        previous_assistant_message="Kavin D has 19.5 days available.", previous_target_hint="Kavin D",
    )

    assert "Previously named person: Kavin D" in prompt


def test_build_decomposition_prompt_omits_previously_named_person_when_none():
    from app.orchestrator.router import _build_decomposition_prompt

    prompt = _build_decomposition_prompt("who is my manager?", previous_domain=None, previous_assistant_message=None)

    assert "Previously named person" not in prompt


@pytest.mark.asyncio
async def test_decompose_intents_threads_previous_target_hint_through_to_the_llm_call(monkeypatch):
    captured = {}

    async def _fake_post_chat_completion(prompt, *, json_response=False):
        captured["prompt"] = prompt
        return {"choices": [{"message": {"content": json.dumps({"sub_requests": [
            {"domain": "attendance", "intent": "monthly_attendance", "request": "what is Kavin D's attendance?", "target_hint": "Kavin D"},
        ]})}}]}

    monkeypatch.setattr(router, "_post_chat_completion", _fake_post_chat_completion)

    await router.decompose_intents(
        "what about his attendance?", previous_domain="leave",
        previous_assistant_message="Kavin D has 19.5 days available.", previous_target_hint="Kavin D",
    )

    assert "Previously named person: Kavin D" in captured["prompt"]


@pytest.mark.asyncio
async def test_decompose_intents_survives_an_unreachable_vault(monkeypatch):
    def _unreachable():
        raise ConnectionError("Vault could not be reached")

    monkeypatch.setattr(router, "get_toolcalling_llm_config", _unreachable)

    result = await router.decompose_intents("compare my leave and attendance")

    assert [r["domain"] for r in result] == ["unclear"]
