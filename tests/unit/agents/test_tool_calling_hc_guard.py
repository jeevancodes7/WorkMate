"""run_employee_agent_graph's classify_intent node -- the Highly Confidential pre-check
(_is_highly_confidential_question / policies.py's HIGHLY_CONFIDENTIAL_REFUSAL, BR-EI-008)."""
import pytest

from agentservice.app.agents.employee import graph as employee_graph
from agentservice.app.agents.employee import policies

CALLER = {"employee_id": "WMI901", "role": "employee", "department": "Software Development"}


@pytest.mark.asyncio
async def test_salary_question_short_circuits_before_any_llm_call():
    window = [{"role": "user", "content": "what is my salary?"}]
    answer, tool_results = await employee_graph.run_employee_agent_graph(CALLER, window, token="tok")
    assert answer == policies.HIGHLY_CONFIDENTIAL_REFUSAL
    assert tool_results == []


@pytest.mark.asyncio
async def test_bank_account_question_short_circuits():
    window = [{"role": "user", "content": "can you tell me someone's bank account number"}]
    answer, tool_results = await employee_graph.run_employee_agent_graph(CALLER, window, token="tok")
    assert answer == policies.HIGHLY_CONFIDENTIAL_REFUSAL
    assert tool_results == []


@pytest.mark.asyncio
async def test_compensation_question_short_circuits():
    window = [{"role": "user", "content": "what's my ctc?"}]
    answer, tool_results = await employee_graph.run_employee_agent_graph(CALLER, window, token="tok")
    assert answer == policies.HIGHLY_CONFIDENTIAL_REFUSAL
    assert tool_results == []
