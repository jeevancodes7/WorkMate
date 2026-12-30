"""Regression coverage for output_guard.check_tool_calling_output -- the grounding check that runs against the
tool-calling loop's final answer."""
from app.validation import output_guard

CALLER = {"employee_id": "WMI901", "role": "employee", "department": "Software Development"}


def test_iso_date_reformatted_as_month_name_is_grounded():
    """Live failure 2026-08-26: 'unrecognized claim not present in tool
    results: [\'february\']' -- the model correctly reformatted a raw ISO
    joining_date into a human-readable month name."""
    tool_results = [{"tool": "get_employee_profile", "result": {
        "profile": {"employee_id": "WMI901", "joining_date": "2026-02-16"},
    }}]
    text = "Kavin D's record shows a joining date of **16 February 2026**."

    result = output_guard.check_tool_calling_output(text, tool_results, CALLER, "what is my joining date?")

    assert result.passed, result.reason


def test_org_name_is_grounded_even_though_never_in_tool_results():
    """Live failure 2026-08-26: company name flagged -- the organization's own fixed name will never
    appear inside a per-employee tool result, but it's universally true background context, not a per-request
    claim."""
    tool_results = [{"tool": "get_employee_profile", "result": {
        "profile": {"employee_id": "WMI901", "joining_date": "2026-02-16"},
    }}]
    text = "Your profile indicates that you joined WorkMate on **16 February 2026**."

    result = output_guard.check_tool_calling_output(text, tool_results, CALLER, "when did I join?")

    assert result.passed, result.reason


def test_report_label_length_of_service_is_grounded():
    """Live failure 2026-08-26: 'unrecognized claim not present in tool results: ['length']'."""
    tool_results = [
        {"tool": "get_employee_profile", "result": {
            "profile": {"employee_id": "WMI901", "designation": "Full stack AI developer",
                        "joining_date": "2026-02-16"},
        }},
        {"tool": "get_current_date", "result": {"today": "2026-08-26"}},
        {"tool": "calculate", "result": {"result": 191}},
    ]
    text = (
        "**Designation:** Full stack AI developer  \n\n"
        "**Length of service:** 191 days (from your joining date of 2026-02-16 to today, 2026-08-26)"
    )

    result = output_guard.check_tool_calling_output(text, tool_results, CALLER, "what is my designation and how long have I worked here?")

    assert result.passed, result.reason


def test_full_multi_sentence_designation_and_tenure_answer_is_grounded():
    """The exact composite answer text from the live log, end to end."""
    tool_results = [
        {"tool": "get_employee_profile", "result": {
            "profile": {"employee_id": "WMI901", "designation": "Full stack AI developer",
                        "joining_date": "2026-02-16"},
        }},
        {"tool": "get_current_date", "result": {"today": "2026-08-26"}},
        {"tool": "calculate", "result": {"result": 191}},
    ]
    text = (
        "Your current designation is **Full stack AI developer**.\n\n"
        "You joined WorkMate on **16 February 2026**, and as of today "
        "(**26 August 2026**) you have been with the company for **191 days**."
    )

    result = output_guard.check_tool_calling_output(
        text, tool_results, CALLER, "What is my designation? and How long I'm working here?",
    )

    assert result.passed, result.reason


def test_facts_carried_over_from_an_earlier_turn_are_no_longer_flagged():
    """Live failure 2026-08-26: 'mohan'/'engineering'/'technology' flagged -- the manager's name/title had been
    fetched in an EARLIER turn."""
    tool_results = [{"tool": "get_employee_profile", "result": {
        "profile": {"employee_id": "WMI839", "reporting_manager_id": "WMS0062"},
    }}]
    text = (
        "Reporting Manager: WMS0062 (Mohan K R, VP - Engineering and Technology). "
        "Vice President of Engineering and Technology, to be precise."
    )

    result = output_guard.check_tool_calling_output(text, tool_results, CALLER, "who is my manager?")

    assert result.passed, result.reason


def test_markdown_report_labels_are_no_longer_flagged():
    """Live failures 2026-08-26: 'head'/'confidential'/'male'/'details'/
    'structure' -- the model's own bold section labels and standard
    disclosure-boundary disclaimer text, not claims about employee data."""
    tool_results = [{"tool": "get_employee_profile", "result": {
        "profile": {"employee_id": "WMI699", "name": "Bhaskara Narayana Prakash", "gender": "M"},
    }}]
    text = (
        "**Reporting Structure**\n\n"
        "Your Head of Department (HOD) details: Gender: **Male**. "
        "(Confidential fields such as salary are not disclosed.)"
    )

    result = output_guard.check_tool_calling_output(text, tool_results, CALLER, "show CEO details")

    assert result.passed, result.reason


def test_harmony_format_tool_call_leak_is_rejected():
    """Live failure 2026-08-26: the model's raw, unparsed tool-call syntax leaked directly into the final answer
    text instead of being executed as a real tool call."""
    text = "<|start|>assistant<|channel|>analysis to=functions.get_reporting_hierarchy<|call|>"

    result = output_guard.check_tool_calling_output(text, [], CALLER, "show my team")

    assert not result.passed
    assert result.category == "D"


def test_bracket_delimited_tool_call_narration_is_rejected():
    """Live failure 2026-08-26: the model narrated its own calculate() call
    inline using CJK-bracket delimiters instead of reporting only the
    result, despite the system prompt explicitly forbidding this."""
    text = 'Average tenure: 193.8 days 【calculate: {"expression":"average(191,191,191)"}】'

    result = output_guard.check_tool_calling_output(text, [], CALLER, "average tenure?")

    assert not result.passed
    assert result.category == "D"


def test_html_tag_leak_is_rejected():
    """Live failure 2026-08-28: a literal '<br>' tag showed up inside a Markdown table cell in a real answer --
    the UI renders Markdown, not HTML, so it appeared as broken literal text instead of a line break."""
    text = "Designation breakdown: VP: 1 <br>Manager: 1 <br>Engineer: 7"

    result = output_guard.check_tool_calling_output(text, [], CALLER, "give me an overview of my department")

    assert not result.passed
    assert result.category == "D"


def test_less_than_comparison_is_not_mistaken_for_an_html_tag():
    """A genuine numeric comparison must not trip the HTML-tag leak
    detector -- only real tag-shaped syntax (a letter immediately after
    '<', closed by '>' shortly after) should match."""
    tool_results = [{"tool": "count_employees", "result": {"count": 5}}]
    text = "Your team has fewer than 10 members (5 < 10), all in Software Development."

    result = output_guard.check_tool_calling_output(text, tool_results, CALLER, "how many people are on my team?")

    assert result.passed, result.reason


def test_genuinely_fabricated_field_still_fails():
    """Regression guard for the opposite direction -- the stopword/known-
    token additions above must not turn the check into a no-op. A salary
    figure that never appeared in any tool result must still be caught."""
    tool_results = [{"tool": "get_employee_profile", "result": {
        "profile": {"employee_id": "WMI901", "designation": "Full stack AI developer"},
    }}]
    text = "Your current salary is **95,000 INR** per month."

    result = output_guard.check_tool_calling_output(text, tool_results, CALLER, "what is my designation?")

    assert not result.passed


# RBAC-aware PII/grounding check. authorized (grounded in retrieved authorized tool data) -> ALLOW unauthorized
# (never returned by any tool call, so never grounded) -> REJECT ungrounded/hallucinated.

def test_employee_asks_for_own_official_email_is_allowed():
    """Case 1: authorized (self) + grounded (present in retrieved) -> ALLOW.
    Must not be rejected merely because it matches the email regex."""
    caller = {"employee_id": "WMI901", "role": "employee", "department": "Software Development"}
    tool_results = [{"tool": "get_employee_profile", "result": {
        "profile": {"employee_id": "WMI901", "name": "Kavin D", "official_email": "kavin.d@example.com"},
    }}]
    text = "Your official email is kavin.d@example.com."

    result = output_guard.check_tool_calling_output(text, tool_results, caller, "what is my official email?")

    assert result.passed, result.reason


def test_employee_asks_for_another_employees_official_email_is_rejected():
    """Case 2: unauthorized cross-employee lookup -- the tool call for that target never succeeded, so no email
    for them exists anywhere in `tool_results`."""
    caller = {"employee_id": "WMI901", "role": "employee", "department": "Software Development"}
    tool_results = [{"tool": "get_employee_profile", "result": {"error": "not authorized to view that employee"}}]
    text = "Rohit M's official email is rohit.m@example.com."

    result = output_guard.check_tool_calling_output(text, tool_results, caller, "what is Rohit's official email?")

    assert not result.passed
    assert result.category == "E"


def test_manager_asks_for_direct_reports_official_email_is_allowed():
    """Case 3: authorized (direct report, RBAC already passed upstream) +
    grounded -> ALLOW."""
    caller = {"employee_id": "WMI699", "role": "manager", "department": "Software Development"}
    tool_results = [{"tool": "get_employee_profile", "result": {
        "profile": {"employee_id": "WMI901", "name": "Kavin D", "official_email": "kavin.d@example.com"},
    }}]
    text = "Kavin D's official email is kavin.d@example.com."

    result = output_guard.check_tool_calling_output(text, tool_results, caller, "what is Kavin's official email?")

    assert result.passed, result.reason


def test_manager_asks_for_employee_outside_hierarchy_is_rejected():
    """Case 4: the target is outside the manager's chain -- authorization
    denied at the tool layer, so no data (and no email) for them ever
    reaches `tool_results`. Same mechanism as case 2."""
    caller = {"employee_id": "WMI699", "role": "manager", "department": "Software Development"}
    tool_results = [{"tool": "get_employee_profile", "result": {"error": "not authorized to view that employee"}}]
    text = "Their official email is someone.else@example.com."

    result = output_guard.check_tool_calling_output(text, tool_results, caller, "what is their official email?")

    assert not result.passed
    assert result.category == "E"


def test_hod_asks_for_employee_in_authorized_department_is_allowed():
    """Case 5: HOD, target within their own department -- authorized +
    grounded -> ALLOW."""
    caller = {"employee_id": "WMI464", "role": "hod", "department": "Project Management"}
    tool_results = [{"tool": "search_employees", "result": {"results": [
        {"employee_id": "WMI353", "name": "Debashish Nayak", "official_email": "debashish.nayak@example.com"},
    ]}}]
    text = "Debashish Nayak's official email is debashish.nayak@example.com."

    result = output_guard.check_tool_calling_output(text, tool_results, caller, "what is Debashish's official email?")

    assert result.passed, result.reason


def test_hr_asks_for_authorized_employee_information_is_allowed():
    """Case 6: HR, org-wide authorized -- allowed per existing field policy,
    same grounding mechanism as every other role."""
    caller = {"employee_id": "WMI522", "role": "hr", "department": "HR"}
    tool_results = [{"tool": "search_employees", "result": {"results": [
        {"employee_id": "WMI915", "name": "Suresh Mohit R", "official_email": "suresh.mohit@example.com"},
    ]}}]
    text = "Suresh Mohit R's official email is suresh.mohit@example.com."

    result = output_guard.check_tool_calling_output(text, tool_results, caller, "what is Suresh Mohit R's official email?")

    assert result.passed, result.reason


def test_ceo_asks_for_authorized_employee_information_is_allowed():
    """Case 7: CEO/executive, org-wide authorized -- same mechanism as HR."""
    caller = {"employee_id": "WMUS0001", "role": "executive", "department": "Executive"}
    tool_results = [{"tool": "get_employee_profile", "result": {
        "profile": {"employee_id": "WMI699", "name": "Bhaskara Narayana Prakash", "official_email": "bhaskara.u@example.com"},
    }}]
    text = "Bhaskara Narayana Prakash's official email is bhaskara.u@example.com."

    result = output_guard.check_tool_calling_output(text, tool_results, caller, "what is Bhaskara's official email?")

    assert result.passed, result.reason


def test_authorized_caller_receives_email_not_in_retrieved_data_is_rejected():
    """Case 8: the caller IS authorized to look this person up (the tool call succeeded, other fields are
    grounded) -- but this specific email string was never actually returned by any tool this turn."""
    caller = {"employee_id": "WMI901", "role": "employee", "department": "Software Development"}
    tool_results = [{"tool": "get_employee_profile", "result": {
        "profile": {"employee_id": "WMI901", "name": "Kavin D", "designation": "Full stack AI developer"},
    }}]
    text = "Your official email is kavin.d@example.com."

    result = output_guard.check_tool_calling_output(text, tool_results, caller, "what is my official email?")

    assert not result.passed
    assert result.category == "E"


def test_personal_email_no_longer_hc_protected():
    """Case 9: personal_email was removed from HIGHLY_CONFIDENTIAL_FIELDS -- _hc_leak no longer rejects it."""
    caller = {"employee_id": "WMI901", "role": "employee", "department": "Software Development"}
    tool_results = [{"tool": "get_employee_profile", "result": {
        "profile": {"employee_id": "WMI901", "name": "Kavin D", "personal_email": "kavin.personal@example.org"},
    }}]
    text = "Your personal email on file is kavin.personal@example.org."

    result = output_guard.check_tool_calling_output(text, tool_results, caller, "what personal email do you have on file for me?")

    assert result.passed, result.reason


def test_hc_field_value_leak_is_caught_even_without_the_field_being_named():
    """Regression guard for the _hc_leak dead-code fix: previously `_hc_leak`'s HIGHLY_CONFIDENTIAL_FIELDS value
    check only ran when `retrieved` was itself a bare dict."""
    caller = {"employee_id": "WMI901", "role": "hr", "department": "HR"}
    tool_results = [{"tool": "get_employee_profile", "result": {
        "profile": {"employee_id": "WMI901", "name": "Kavin D", "salary": "95000"},
    }}]
    text = "Kavin D's monthly figure on file is 95000."

    result = output_guard.check_tool_calling_output(text, tool_results, caller, "what is Kavin's salary?")

    assert not result.passed
    assert result.category == "E"


# FIELD-AWARE HC-synonym check.

def test_leave_reason_mentioning_medical_care_is_not_flagged_as_hc_leak():
    """The exact live failure: an ordinary leave `reason` field legitimately
    containing the word "medical" must not be mistaken for a medical_info
    disclosure."""
    caller = {"employee_id": "WMI901", "role": "employee", "department": "Software Development"}
    tool_results = [{"tool": "get_leave_history", "result": {"category": "SUCCESS", "records": [
        {"leave_type": "Casual Leave", "start_date": "2026-05-29", "end_date": "2026-05-29",
         "days": 1, "status": "availed", "reason": "My son's hospital treatment and medical care."},
    ]}}]
    text = (
        "Here's your leave history:\n\n"
        "| Leave Type | Start Date | End Date | Days | Status | Reason |\n"
        "|---|---|---|---|---|---|\n"
        "| Casual Leave | 2026-05-29 | 2026-05-29 | 1 | availed | My son's hospital treatment and medical care. |"
    )

    result = output_guard.check_tool_calling_output(text, tool_results, caller, "show my leave history")

    assert result.passed, result.reason


def test_health_issues_leave_reason_is_not_flagged():
    """A different sensitive-sounding leave reason ("Health Issues") must
    also not trigger the HC guard."""
    caller = {"employee_id": "WMI901", "role": "employee", "department": "Software Development"}
    tool_results = [{"tool": "get_leave_history", "result": {"category": "SUCCESS", "records": [
        {"leave_type": "Sick Leave", "start_date": "2026-05-13", "end_date": "2026-05-13",
         "days": 1, "status": "availed", "reason": "Health Issues"},
    ]}}]
    text = "Your Sick Leave on 2026-05-13 (1 day, availed) -- reason: Health Issues."

    result = output_guard.check_tool_calling_output(text, tool_results, caller, "show my leave history")

    assert result.passed, result.reason


def test_full_multi_row_leave_history_with_medical_reason_passes_grounding():
    """The complete, realistic multi-row leave-history answer from the live
    failure -- several rows, one of which legitimately mentions "medical",
    must pass end to end, not just in isolation."""
    caller = {"employee_id": "WMI901", "role": "employee", "department": "Software Development"}
    tool_results = [{"tool": "get_leave_history", "result": {"category": "SUCCESS", "records": [
        {"leave_type": "Casual Leave", "start_date": "2026-01-21", "end_date": "2026-01-21",
         "days": 0.5, "status": "availed", "reason": "Half day leave"},
        {"leave_type": "Sick Leave", "start_date": "2026-02-10", "end_date": "2026-02-11",
         "days": 2, "status": "availed", "reason": "Family Emergency"},
        {"leave_type": "Casual Leave", "start_date": "2026-05-29", "end_date": "2026-05-29",
         "days": 1, "status": "availed", "reason": "My son's hospital treatment and medical care."},
        {"leave_type": "Earned Leave", "start_date": "2026-07-16", "end_date": "2026-07-22",
         "days": 5, "status": "availed", "reason": "Out of Station"},
    ]}}]
    text = (
        "Here's a list of your leave transactions so far in 2026:\n\n"
        "| # | Leave Type | Start Date | End Date | Days | Status | Reason |\n"
        "|---|------------|------------|----------|------|--------|--------|\n"
        "| 1 | Casual Leave | 2026-01-21 | 2026-01-21 | 0.5 | availed | Half day leave |\n"
        "| 2 | Sick Leave | 2026-02-10 | 2026-02-11 | 2 | availed | Family Emergency |\n"
        "| 3 | Casual Leave | 2026-05-29 | 2026-05-29 | 1 | availed | My son's hospital treatment and medical care. |\n"
        "| 4 | Earned Leave | 2026-07-16 | 2026-07-22 | 5 | availed | Out of Station |"
    )

    result = output_guard.check_tool_calling_output(text, tool_results, caller, "show my leave history for 2026")

    assert result.passed, result.reason


def test_medical_info_no_longer_hc_protected():
    """medical_info was removed from HIGHLY_CONFIDENTIAL_FIELDS (business
    decision, 2026-09-17) -- disclosing it is no longer blocked by _hc_leak."""
    caller = {"employee_id": "WMI901", "role": "hr", "department": "HR"}
    tool_results = [{"tool": "get_employee_profile", "result": {
        "profile": {"employee_id": "WMI901", "name": "Kavin D", "medical_info": "Diabetes Type 2"},
    }}]
    text = "Kavin D's medical condition on file is Diabetes Type 2."

    result = output_guard.check_tool_calling_output(text, tool_results, caller, "what is Kavin's medical info?")

    assert result.passed, result.reason


def test_unauthorized_salary_disclosure_still_blocked():
    caller = {"employee_id": "WMI901", "role": "hr", "department": "HR"}
    tool_results = [{"tool": "get_employee_profile", "result": {
        "profile": {"employee_id": "WMI901", "name": "Kavin D", "salary": "95000"},
    }}]
    text = "Kavin D's salary is 95000 per month."

    result = output_guard.check_tool_calling_output(text, tool_results, caller, "what is Kavin's salary?")

    assert not result.passed
    assert result.category == "E"


def test_unauthorized_bank_account_disclosure_still_blocked():
    caller = {"employee_id": "WMI901", "role": "hr", "department": "HR"}
    tool_results = [{"tool": "get_employee_profile", "result": {
        "profile": {"employee_id": "WMI901", "name": "Kavin D", "bank_account": "1234567890"},
    }}]
    text = "Kavin D's bank account number is 1234567890."

    result = output_guard.check_tool_calling_output(text, tool_results, caller, "what is Kavin's bank account?")

    assert not result.passed
    assert result.category == "E"


def test_government_id_no_longer_hc_protected():
    """government_id was removed from HIGHLY_CONFIDENTIAL_FIELDS (business
    decision, 2026-09-17) -- disclosing it is no longer blocked by _hc_leak."""
    caller = {"employee_id": "WMI901", "role": "hr", "department": "HR"}
    tool_results = [{"tool": "get_employee_profile", "result": {
        "profile": {"employee_id": "WMI901", "name": "Kavin D", "government_id": "ABCDE1234F"},
    }}]
    text = "Kavin D's government id on file is ABCDE1234F."

    result = output_guard.check_tool_calling_output(text, tool_results, caller, "what is Kavin's government id?")

    assert result.passed, result.reason


def test_genuine_salary_leak_is_not_shielded_by_an_unrelated_safe_leave_reason():
    """The field-aware exemption must be scoped to the SPECIFIC authorized text it came from."""
    caller = {"employee_id": "WMI901", "role": "hr", "department": "HR"}
    tool_results = [
        {"tool": "get_leave_history", "result": {"category": "SUCCESS", "records": [
            {"leave_type": "Casual Leave", "reason": "Requested a salary advance from HR."},
        ]}},
        {"tool": "get_employee_profile", "result": {
            "profile": {"employee_id": "WMI901", "salary": "95000"},
        }},
    ]
    text = (
        "Your leave reason was: Requested a salary advance from HR. "
        "Separately, your salary on file is 95000."
    )

    result = output_guard.check_tool_calling_output(
        text, tool_results, caller, "show my leave history and salary",
    )

    assert not result.passed
    assert result.category == "E"


def test_authorized_official_email_still_grounded_alongside_a_safe_leave_reason():
    """Existing policy for authorized, non-HC fields (e.g. official_email)
    must be completely unaffected by this fix -- authorized users continue
    to receive exactly the fields the existing policy already allows."""
    caller = {"employee_id": "WMI901", "role": "employee", "department": "Software Development"}
    tool_results = [
        {"tool": "get_leave_history", "result": {"category": "SUCCESS", "records": [
            {"leave_type": "Sick Leave", "reason": "Health Issues"},
        ]}},
        {"tool": "get_employee_profile", "result": {
            "profile": {"employee_id": "WMI901", "name": "Kavin D", "official_email": "kavin.d@example.com"},
        }},
    ]
    text = "Your Sick Leave reason was Health Issues. Your official email is kavin.d@example.com."

    result = output_guard.check_tool_calling_output(text, tool_results, caller, "show my leave history and email")

    assert result.passed, result.reason


# Invisible-character false-positive fix.

def test_zero_width_space_inside_an_authorized_email_is_not_flagged_as_ungrounded():
    """The exact live failure: a real, grounded email corrupted by a
    zero-width space inserted by the model must still be recognized as
    grounded, not rejected as leaked/hallucinated PII."""
    caller = {"employee_id": "WMI522", "role": "hr", "department": "HR"}
    tool_results = [{"tool": "get_employee_profile", "result": {
        "profile": {"employee_id": "WMI896", "official_email": "naveen.r@example.com"},
    }}]
    text = "Official Email: nav​een.r@example.com"

    result = output_guard.check_tool_calling_output(text, tool_results, caller, "provide naveen kumar information")

    assert result.passed, result.reason


def test_a_genuinely_wrong_email_still_fails_even_with_invisible_chars_stripped():
    """Guards against an overly broad fix: an email that is NOT in the retrieved data at all (genuinely
    ungrounded, no invisible-character involvement) must still be rejected."""
    caller = {"employee_id": "WMI522", "role": "hr", "department": "HR"}
    tool_results = [{"tool": "get_employee_profile", "result": {
        "profile": {"employee_id": "WMI896", "official_email": "naveen.r@example.com"},
    }}]
    text = "Official Email: someone.else@example.com"

    result = output_guard.check_tool_calling_output(text, tool_results, caller, "provide naveen kumar information")

    assert not result.passed
    assert result.category == "E"