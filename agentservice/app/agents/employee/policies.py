"""Employee Agent policy constants (BR-EI-003..010)."""
from libs import synthetic_org


# Mirrors security/keycloak_integration/authorization.py::HIGHLY_CONFIDENTIAL_FIELDS
# exactly. Never disclosed to ANY role, no exceptions (BR-EI-008).
HIGHLY_CONFIDENTIAL_FIELDS = {
    "bank_account",
    "salary",
    "compensation",
}


# Employee-role self-lookup, restricted disclosure: BR-EI-003 already lets Employee see their OWN profile
# including manager chain -- but the live tool-calling path was returning that chain's FULL rows.
CEO = synthetic_org.CEO
FOUNDER = synthetic_org.FOUNDER
DEPARTMENT_HOD_MAP = dict(synthetic_org.DEPARTMENT_HEADS)


# Bound on the tool-calling loop (run_tool_calling_loop) -- a confused model repeatedly requesting tools without
# ever settling on a final answer must not be able to loop indefinitely.
MAX_TOOL_CALL_ITERATIONS = 20


ZERO_HALLUCINATION_RESPONSE = (
    "I'm unable to provide a verified answer because the requested employee information "
    "is unavailable, cannot be validated, or falls outside the supported business rules.\n"
    "To ensure accuracy, I cannot generate or assume employee information.\n"
    "Please contact the HR Department for further assistance."
)

# Fixed, never LLM-generated -- confirmed via live testing that meta-questions about the agent itself ("who are
# you", "what's your role") fell through to a generic clarification instead of a real answer.
AGENT_SELF_DESCRIPTION = (
    "I'm WorkMate, your HR assistant. I can help with:\n"
    "- Employee Information -- your own profile, searching a colleague by name, and "
    "reporting-hierarchy questions (who reports to you, or who your manager is)\n"
    "- Leave -- your leave balance, leave history, and team/department leave calendars\n"
    "- Attendance -- your daily/monthly attendance, working hours, and attendance "
    "exceptions\n"
    "For yourself, or for others if your role authorizes it. I can't make changes to "
    "employee records, leave, or attendance -- please contact HR for those."
)


# Fixed, never LLM-generated -- same rationale as AGENT_SELF_DESCRIPTION/ OFF_TOPIC_RESPONSE above, and required
# by the same principle SAD Section 7 names for jailbreak/injection protection generally.
INPUT_GUARD_REJECTION_RESPONSE = (
    "I can't process that request. Please rephrase your question about "
    "employee information, and avoid including instructions directed at me "
    "or sensitive personal data in your message."
)


HIGHLY_CONFIDENTIAL_REFUSAL = (
    "I'm not able to share that. Personal mobile number, personal email, home address, "
    "government-issued identification numbers, bank account details, salary and "
    "compensation, medical information, and emergency contact details are never "
    "disclosed by this system, regardless of role -- please contact HR for that "
    "information."
)