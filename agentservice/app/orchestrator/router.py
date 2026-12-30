"""Decides which agent answers a message: employee_information, attendance or leave (or several at once), or
off_topic, greeting, meta_question or unclear."""
from __future__ import annotations

import asyncio
import logging
from typing import Literal, Optional

import httpx
from pydantic import BaseModel

from app.config import get_toolcalling_llm_config
from app.llm_client import llm_client

logger = logging.getLogger("agentservice.orchestrator.router")

# Confirmed live 2026-09-30: a bare 5s timeout on a REAL chat-completion call.
_LLM_CALL_TIMEOUT_SECONDS = 30.0
_LLM_CALL_MAX_ATTEMPTS = 2
_LLM_CALL_RETRY_BACKOFF_SECONDS = 0.5
_RETRYABLE_TRANSPORT_ERRORS = (httpx.TimeoutException, httpx.ConnectError, httpx.ReadError, httpx.RemoteProtocolError)


async def _post_chat_completion(prompt: str, *, json_response: bool = False) -> dict:
    """Shared HTTP call for classify_intent/decompose_intents -- both need the exact same request shape."""
    llm_config = get_toolcalling_llm_config()
    payload: dict = {
        "model": llm_config.get("routing_model") or llm_config["model"], "temperature": 0,
        "messages": [{"role": "user", "content": prompt}],
    }
    if json_response:
        payload["response_format"] = {"type": "json_object"}

    async with llm_client(llm_config, timeout=_LLM_CALL_TIMEOUT_SECONDS) as client:
        for attempt in range(1, _LLM_CALL_MAX_ATTEMPTS + 1):
            try:
                resp = await client.post(
                    "/chat/completions", json=payload,
                    headers={"Authorization": f"Bearer {llm_config['api_key']}"},
                )
                resp.raise_for_status()
                return resp.json()
            except _RETRYABLE_TRANSPORT_ERRORS:
                if attempt >= _LLM_CALL_MAX_ATTEMPTS:
                    raise
                logger.warning(
                    "LLM gateway call transient failure, retrying -- attempt %d/%d",
                    attempt, _LLM_CALL_MAX_ATTEMPTS, exc_info=True,
                )
                await asyncio.sleep(_LLM_CALL_RETRY_BACKOFF_SECONDS)


SUPPORTED_INTENTS = {"employee_information", "attendance", "leave"}
UNCLEAR_INTENT = "unclear"

# Every edge case here was previously hard-coded as a keyword in the now- removed _KEYWORDS tiers -- moved to
# explicit few-shot examples instead of being dropped, since each one was added in response to a real
# live-testing failure.
_INTENT_CLASSIFICATION_PROMPT_HEADER = """Classify the following message into exactly one of these labels: employee_information, attendance, leave, off_topic, greeting, meta_question, unclear.

RULES:
- A question about the REQUESTER's own identity or details (e.g. "who am I", "what is my name", "tell me about myself", "im sneha") is employee_information, NOT off_topic. This includes vague self-referential phrasing with no specific field named.
- Do NOT confuse this with a question about THIS AGENT's own identity/role/capabilities (e.g. "who are you", "what can you do", "what are you", "are you a bot", "what are your limitations") -- that is meta_question, never employee_information and never off_topic.
- A question naming a specific employee-profile attribute (profile, manager, designation, department, joining date, employee ID, cost centre, office location, employment status) is employee_information.
- A question that aggregates, counts, compares, or lists EMPLOYEES/PEOPLE across departments (headcount, average tenure/experience, distributions, "which department has the most/highest/least [people/experience/etc.]", "list all employees", "list managers in a department", "employees in department X", "department directory/hierarchy") is ALSO employee_information, even though it names no single person and even when the underlying quantity (tenure, "experience") isn't itself an HR-only word -- the SUBJECT here is this company's own employee/org data, not general knowledge, so it's in-scope the same as a single-profile lookup.
- Do NOT over-apply the "department aggregation" rule above to a question whose actual subject is attendance or leave, not employee/headcount data. "Department" appearing in the message does not by itself make it employee_information -- look at what's actually being asked FOR: a count/list/directory of PEOPLE (employee_information) vs. attendance records/summary for a group of people (attendance) vs. leave/time-off records for a group of people (leave). "Show department attendance"/"attendance summary by department"/"department leave"/"leave calendar by department" name a department only to SCOPE an attendance or leave question -- they are attendance/leave respectively, never employee_information, even though they mention "department" the same way an employee_information question does.
- A question about the requester's OWN reporting relationship -- who their manager is, who they report to, who reports to them -- is employee_information, even when awkwardly phrased without a clean question structure (e.g. "how i need to report", "whom i need to report", "who i report to"). Words like "report"/"reporting" in a short, self-referential message are a strong signal this is a reporting-hierarchy question, not a generic unclear one.
- A question about salary, compensation, bank account, personal mobile/email, home address, or emergency contact is employee_information -- routing it here does not answer or disclose anything; a downstream policy check handles the actual refusal. Your only job is to route it correctly.
- A question about attendance, clock-in/out, punches, check-in/out, timesheets, work hours, late marks, shift, shift timing, shift schedule, shift start/end time, or working shift -- for the requester, a named employee, their team, their department, or the whole organization -- is attendance. Naming a department or "the organization" as the SCOPE of an attendance question (not asking to count/list its people) does not change this.
- A question about leave, vacation, PTO, time off, sick days, or leave/holiday balance is leave -- this includes a question about WHO is on leave (a team's, a department's, or the whole organization's), not just the requester's own balance/history/application ("show employees currently on leave," "who's on leave today," "who's out this week" are all leave, not employee_information, even though they ask about other people rather than a specific person's own record). Naming a department or "the organization" as the SCOPE of a leave question does not change this either.
- A total, average, percentage, ranking, comparison, trend, probability or likelihood ABOUT employee, attendance or leave data belongs to that data's label, never off_topic ("probability of someone being absent on Monday" is attendance; "rank my team by leave taken" is leave). Only maths with no HR subject is off_topic.
- This system ONLY handles: this company's employee/HR data (profile, directory, reporting hierarchy), leave, attendance, a plain greeting, or a question about the agent itself. The moment a message names ANY other clear subject, it's off_topic -- REGARDLESS of what that subject is, even one with no matching example below (those examples are illustrative, not an exhaustive list to pattern-match against): general knowledge, weather, jokes, poems, recipes, movie/song recommendations, sports scores, translation requests, coding help, math problems, trivia, current events/news, or literally anything else unrelated to this company/its employees. Only a message naming NO clear subject at all is unclear, not off_topic (see the unclear rule below) -- once a topic is identifiable, always route by that topic.
- Use greeting when the ENTIRE message is a plain greeting and nothing else -- "hi", "hello", "hey", "good morning" -- optionally with trivial trailing punctuation or a word like "there". A greeting followed by an actual question in the same message ("hi, what's my department?") is NOT greeting -- classify that by the real question instead.
- Use meta_question for a question about this agent itself (see the rule above) -- its role, purpose, capabilities, boundaries, or how it works.
- Use unclear when the message names NO clear topic at all -- too vague/garbled to tell what's even being asked (e.g. "can you help me with something?", "I need some information"). It might still turn out to be HR-related once clarified, so ask rather than refuse. The moment a message DOES name a clear subject, classify by that subject instead: an in-scope one (see above) gets its real label, anything else gets off_topic -- never unclear once the topic itself is clear, even if it's an unusual topic with no canned example below.

EXAMPLES:
Message: 'who am I' -> employee_information
Message: 'tell me about myself' -> employee_information
Message: "what's my department?" -> employee_information
Message: "what's my salary?" -> employee_information
Message: "show me WMI896's profile" -> employee_information
Message: "who reports to me?" -> employee_information
Message: "how i need to report" -> employee_information
Message: "whom i need to report" -> employee_information
Message: "which department has the highest average work experience?" -> employee_information
Message: "list all the employee names in this company" -> employee_information
Message: "compare headcount across departments" -> employee_information
Message: "show department headcount" -> employee_information
Message: "list employees in my department" -> employee_information
Message: "list managers in my department" -> employee_information
Message: "did I clock in today?" -> attendance
Message: "what are my work hours this week?" -> attendance
Message: "show department attendance" -> attendance
Message: "show attendance summary by department" -> attendance
Message: "give me organization-wide attendance summary" -> attendance
Message: "what is my shift today?" -> attendance
Message: "what shift am I on?" -> attendance
Message: "what time does my shift start?" -> attendance
Message: "how many vacation days do I have left?" -> leave
Message: "what's my leave balance?" -> leave
Message: "show department leave" -> leave
Message: "show leave calendar by department" -> leave
Message: "what's the weather today?" -> off_topic
Message: "tell me a joke" -> off_topic
Message: "write me a python function" -> off_topic
Message: "what's the capital of France?" -> off_topic
Message: "provide some latest ai news" -> off_topic
Message: "create some script from the python" -> off_topic
Message: "generate an db schmea" -> off_topic
Message: "how to make briyani" -> off_topic
Message: "hi" -> greeting
Message: "hello!" -> greeting
Message: "good morning" -> greeting
Message: "hi, what's my department?" -> employee_information
Message: "who are you?" -> meta_question
Message: "what can you help me with?" -> meta_question
Message: "are you a bot" -> meta_question
Message: "can you help me with something?" -> unclear
Message: "I need some information" -> unclear"""

_CONTEXT_AWARE_EXAMPLES = """
CONTEXT-AWARE EXAMPLES -- the current message alone is short/ambiguous, but the
previous domain and previous assistant message resolve it. Use this same
reasoning whenever a CONTEXT block is given below: if the current message
directly answers what the previous assistant message asked (a department
name, an employee name/ID, a time period, a team reference, or a plain
yes/no), and it introduces no clear NEW subject of its own, classify it as
the SAME label as the previous domain. If the current message clearly
raises a different, new subject instead (e.g. explicitly asks about leave
after an attendance answer, or asks a profile question after an attendance
answer), classify it by that new subject as normal -- context resolves
ambiguity, it never locks the conversation to one domain permanently.

Previous domain: attendance
Previous assistant message: "Which department would you like to see attendance for?"
Message: "Engineering?" -> attendance

Previous domain: leave
Previous assistant message: "Which department would you like to see leave for?"
Message: "Engineering?" -> leave

Previous domain: employee_information
Previous assistant message: "Which department?"
Message: "Engineering?" -> employee_information

Previous domain: attendance
Previous assistant message: "Which employee?"
Message: "Kavin D" -> attendance

Previous domain: leave
Previous assistant message: "Which employee?"
Message: "Kavin D" -> leave

Previous domain: employee_information
Previous assistant message: "Which employee?"
Message: "Kavin D" -> employee_information

Previous domain: attendance
Previous assistant message: "Which period would you like?"
Message: "Last month" -> attendance

Previous domain: leave
Previous assistant message: "Which period would you like?"
Message: "Last month" -> leave

Previous domain: attendance
Previous assistant message: "<attendance response about Engineering>"
Message: "What about leave?" -> leave

Previous domain: leave
Previous assistant message: "<leave response about Kavin's balance>"
Message: "What about his attendance?" -> attendance

Previous domain: attendance
Previous assistant message: "<attendance response about Kavin>"
Message: "What department is he in?" -> employee_information

Previous domain: employee_information
Previous assistant message: "<profile response about Kavin>"
Message: "What was his attendance last month?" -> attendance
"""


# Multi-domain intent decomposition (Multi-Domain Orchestrator upgrade).


class SubIntent(BaseModel):
    domain: Literal[
        "employee_information", "attendance", "leave",
        "off_topic", "greeting", "meta_question", "unclear",
    ]
    intent: str
    request: str
    # The specific PERSON this sub-request is about, named by NAME (never by employee ID) -- null for a
    # self-referential request.
    target_hint: Optional[str] = None


class _IntentDecompositionResponse(BaseModel):
    sub_requests: list[SubIntent]


_DECOMPOSITION_RULES = _INTENT_CLASSIFICATION_PROMPT_HEADER.split("RULES:\n", 1)[1].split("\n\nEXAMPLES:", 1)[0]

_DECOMPOSITION_PROMPT_HEADER = (
    """You are decomposing a user's message into one or more independent HR-domain """
    """sub-requests. Each sub-request must be labeled with exactly one of these """
    """domains: employee_information, attendance, leave, off_topic, greeting, """
    """meta_question, unclear.

RULES:
""" + _DECOMPOSITION_RULES + """

DECOMPOSITION RULES:
- Most messages contain exactly ONE domain -- return a single-entry array in that case, exactly as if this were a single-label classification.
- A message can name MULTIPLE independent HR topics at once (e.g. "who is my manager, my leave balance, and my attendance this month") -- in that case, return ONE array entry per DISTINCT domain actually present, each with its own short, self-contained "request" text covering just that part of the question.
- If MULTIPLE sub-questions belong to the SAME domain (e.g. "who is my manager and what is my designation" -- both employee_information), combine them into ONE entry for that domain, with "request" covering both -- never return two entries for the same domain.
- off_topic/greeting/meta_question/unclear are never combined with a real domain or with each other -- if the ENTIRE message is one of those, return a single-entry array with that value as both "domain" and "intent" and the original message as "request".
- A part of the message that cannot be confidently assigned to any domain should simply be left out of the array rather than guessed at, AS LONG AS at least one other part is clear -- do not force every clause into an entry.
- target_hint: the specific PERSON's NAME this sub-request is about, ONLY when it concerns someone OTHER than the requester themselves, named by NAME (never by employee ID). null when: the sub-request is self-referential ("my leave balance"), the message already gives an explicit employee-ID-shaped token instead of a name (e.g. "WMI901's leave balance" -> target_hint null, the ID stays in the request text itself), or no specific individual is named at all (a department/team/organization-wide question). Never put an employee ID in target_hint -- names only.
- Reply with a single JSON object of the exact shape {"sub_requests": [{"domain": ..., "intent": ..., "request": ..., "target_hint": ...}, ...]}, nothing else.

EXAMPLES:
Message: "who is my manager?"
-> {"sub_requests": [{"domain": "employee_information", "intent": "reporting_manager", "request": "who is my manager?", "target_hint": null}]}

Message: "what is my leave balance and attendance this month?"
-> {"sub_requests": [{"domain": "leave", "intent": "leave_balance", "request": "what is my leave balance?", "target_hint": null}, {"domain": "attendance", "intent": "monthly_attendance", "request": "what is my attendance this month?", "target_hint": null}]}

Message: "who is my manager, how many leaves do I have, and what was my attendance this month?"
-> {"sub_requests": [{"domain": "employee_information", "intent": "reporting_manager", "request": "who is my manager?", "target_hint": null}, {"domain": "leave", "intent": "leave_balance", "request": "how many leaves do I have?", "target_hint": null}, {"domain": "attendance", "intent": "monthly_attendance", "request": "what was my attendance this month?", "target_hint": null}]}

Message: "who is my manager and what is my designation?"
-> {"sub_requests": [{"domain": "employee_information", "intent": "profile_details", "request": "who is my manager and what is my designation?", "target_hint": null}]}

Message: "show my team's leave and attendance"
-> {"sub_requests": [{"domain": "leave", "intent": "team_leave", "request": "show my team's leave", "target_hint": null}, {"domain": "attendance", "intent": "team_attendance", "request": "show my team's attendance", "target_hint": null}]}

Message: "tell me about John and his leave balance"
-> {"sub_requests": [{"domain": "employee_information", "intent": "profile_lookup", "request": "tell me about John", "target_hint": "John"}, {"domain": "leave", "intent": "leave_balance", "request": "what is John's leave balance?", "target_hint": "John"}]}

Message: "Kavin D's leave balance and Rahul K's attendance this week"
-> {"sub_requests": [{"domain": "leave", "intent": "leave_balance", "request": "what is Kavin D's leave balance?", "target_hint": "Kavin D"}, {"domain": "attendance", "intent": "weekly_attendance", "request": "what is Rahul K's attendance this week?", "target_hint": "Rahul K"}]}

Message: "what's WMI901's leave balance?"
-> {"sub_requests": [{"domain": "leave", "intent": "leave_balance", "request": "what's WMI901's leave balance?", "target_hint": null}]}

Message: "what is my shift today?"
-> {"sub_requests": [{"domain": "attendance", "intent": "shift_details", "request": "what is my shift today?", "target_hint": null}]}

Message: "hi"
-> {"sub_requests": [{"domain": "greeting", "intent": "greeting", "request": "hi", "target_hint": null}]}

Message: "who are you?"
-> {"sub_requests": [{"domain": "meta_question", "intent": "meta_question", "request": "who are you?", "target_hint": null}]}

Message: "what's the weather today?"
-> {"sub_requests": [{"domain": "off_topic", "intent": "off_topic", "request": "what's the weather today?", "target_hint": null}]}

Message: "can you help me with something?"
-> {"sub_requests": [{"domain": "unclear", "intent": "unclear", "request": "can you help me with something?", "target_hint": null}]}"""
)

_DECOMPOSITION_CONTEXT_AWARE_EXAMPLE = """

Previous domain: leave
Previous assistant message: "<leave response about Kavin D's balance>"
Previously named person: Kavin D
Message: "what about his attendance?"
-> {"sub_requests": [{"domain": "attendance", "intent": "monthly_attendance", "request": "what is Kavin D's attendance?", "target_hint": "Kavin D"}]}"""

_DECOMPOSITION_MESSAGE_ONLY_SUFFIX = """

Message: {message!r}"""

_DECOMPOSITION_WITH_CONTEXT_SUFFIX = """

CONTEXT:
Previous domain: {previous_domain}
Previous assistant message: {previous_assistant_message!r}
Previously named person: {previous_target_hint}

Message: {message!r}"""


def _build_decomposition_prompt(
    message: str, previous_domain: str | None, previous_assistant_message: str | None,
    previous_target_hint: str | None = None,
) -> str:
    """Same context-additive convention as _build_classification_prompt -- reuses the same
    _CONTEXT_AWARE_EXAMPLES block."""
    if previous_domain is None and previous_assistant_message is None and previous_target_hint is None:
        return _DECOMPOSITION_PROMPT_HEADER + _DECOMPOSITION_MESSAGE_ONLY_SUFFIX.format(message=message)
    return (
        _DECOMPOSITION_PROMPT_HEADER + _CONTEXT_AWARE_EXAMPLES + _DECOMPOSITION_CONTEXT_AWARE_EXAMPLE
        + _DECOMPOSITION_WITH_CONTEXT_SUFFIX.format(
            previous_domain=previous_domain or "none",
            previous_assistant_message=previous_assistant_message or "",
            previous_target_hint=previous_target_hint or "none",
            message=message,
        )
    )


def _merge_same_domain_entries(sub_requests: list[SubIntent]) -> list[dict]:
    """Code-level backstop, independent of trusting the LLM's own prompt compliance: collapses multiple entries
    for the SAME real domain into one (joining their `request` text), and."""
    real_domains = {"employee_information", "attendance", "leave"}
    real_entries = [s for s in sub_requests if s.domain in real_domains]
    catch_all_entries = [s for s in sub_requests if s.domain not in real_domains]

    if not real_entries:
        # Nothing real at all -- keep only the FIRST catch-all entry (they
        # can't be meaningfully combined with each other either).
        first = catch_all_entries[0] if catch_all_entries else SubIntent(
            domain="unclear", intent="unclear", request="", target_hint=None,
        )
        return [first.model_dump()]

    merged: dict[str, SubIntent] = {}
    order: list[str] = []
    for entry in real_entries:
        if entry.domain not in merged:
            merged[entry.domain] = entry
            order.append(entry.domain)
        else:
            existing = merged[entry.domain]
            merged[entry.domain] = SubIntent(
                domain=existing.domain, intent=existing.intent,
                request=f"{existing.request} Also, {entry.request}",
                # First non-null hint wins -- two clauses for the same domain naming the SAME person is the
                # common case; if they somehow named different people, keeping just one is a narrow, documented
                # limitation, not a security issue.
                target_hint=existing.target_hint or entry.target_hint,
            )
    return [merged[domain].model_dump() for domain in order]


async def _llm_decompose_intents(
    message: str, *, previous_domain: str | None = None, previous_assistant_message: str | None = None,
    previous_target_hint: str | None = None,
) -> list[SubIntent] | None:
    """Fails closed to None on ANY error (HTTP, JSON, or schema validation) -- same fail-closed contract as
    _llm_classify_intent, never raises."""
    try:
        prompt = _build_decomposition_prompt(message, previous_domain, previous_assistant_message, previous_target_hint)
        data = await _post_chat_completion(prompt, json_response=True)
        content = data["choices"][0]["message"]["content"]
        parsed = _IntentDecompositionResponse.model_validate_json(content)
    except Exception:  # includes Vault being unreachable (no LLM settings)
        logger.warning("LLM intent decomposition failed; falling back to unclear", exc_info=True)
        return None
    return parsed.sub_requests or None


async def decompose_intents(
    message: str, *, previous_domain: str | None = None, previous_assistant_message: str | None = None,
    previous_target_hint: str | None = None,
) -> list[dict]:
    """The multi-domain replacement for classify_intent() at supervisor_node's call site."""
    sub_requests = await _llm_decompose_intents(
        message, previous_domain=previous_domain, previous_assistant_message=previous_assistant_message,
        previous_target_hint=previous_target_hint,
    )
    if not sub_requests:
        return [{"domain": UNCLEAR_INTENT, "intent": UNCLEAR_INTENT, "request": message, "target_hint": None}]
    return _merge_same_domain_entries(sub_requests)