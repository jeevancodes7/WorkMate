# GreytHR Field Trace

Field-level audit of every production GET tool across the Employee Information, Leave, and Attendance agents — traced from the LLM's tool schema down through the auth wrapper, MCP call, and GreytHR endpoint, back up through every filter to what the model actually sees. Read-only audit — no code was changed.

**Scope:** 40 registered tools (17 Employee Information, 10 Leave, 18 Attendance — 5 of which are structurally dead write tools).

## Legend

| Tag | Meaning |
|---|---|
| `API-ONLY` | Retrieved from GreytHR, never reaches the LLM |
| `DERIVED` | Computed in this codebase, not a raw GreytHR field |
| `HC-FILTERED` | Stripped unconditionally (bank_account/salary/compensation) |
| `SELF-ONLY` | Stripped unless viewing your own record |
| `ALLOW-LIST` | Stripped by a fixed field allow-list |
| `LLM-VISIBLE` | Reaches the model |
| `STUB` | Zero GreytHR call, fixed response |
| `DEAD` | Excluded from the model's tool list entirely |

## Key findings

**1. Employee — biggest mismatch in the audit.** `get_employee_profile`'s own tool description tells the model: *"if the user asks about shift, division, location, states, project code, PMS eligibility, claim reviewer level, etc., it's already in this result, just look for the matching key."* It never is. `employee_query.get_profile()` genuinely retrieves all of it — plus `official_email`, `gender`, `birthday`, `years_in_job`, `years_in_service`, `manager_email`, and every dynamic GreytHR category — but `tool_calling_tools.py`'s `EMPLOYEE_DATA_ALLOWED_FIELDS` check (a fixed 12-name allow-list) silently drops all of it before the LLM sees the response. The same fields **are** visible for the identical employee through `search_employees`, `get_team_directory`, and `query_employees` — none of which apply that allow-list, only HC-stripping. A caller can learn strictly more about one person via `query_employees(filters=[employee_id=X])` than via `get_employee_profile(X)`.

**2. Leave — 4 of 10 tools are stubs the schema doesn't admit to.** `get_leave_types`, `get_pending_team_leave_requests`, `get_holiday_calendar`, and `get_leave_request_status` make zero GreytHR calls — each unconditionally returns `{"category":"NOT_AVAILABLE"}`. Their tool schemas don't say this: `get_leave_types`'s description reads "use this instead of guessing what leave types exist," and `get_leave_request_status`'s stub response is further rewritten by `tool_calling_tools.py` into a generic "no leave request found with that ID" — indistinguishable from a real not-found, for every single call, regardless of ID.

**3. Attendance — zero field-level filtering anywhere.** Leave strips `reason` from a non-self record; Employee strips HC fields and an allow-list. Attendance has no equivalent at any layer — authorization only ever gates *whose* record is visible, never which fields of it. Once a target is authorized, every field this codebase computes for that record reaches the LLM. `agent.py`'s own `_authorize()` even returns an `allowed_fields` key (always `None`) that is never read anywhere in this domain — a vestigial hook for a filter that was never built.

**4. No salary/bank data exists anywhere in this pipeline.** `HIGHLY_CONFIDENTIAL_FIELDS` (`bank_account`/`salary`/`compensation`) are stripped unconditionally wherever HC-filtering runs — but no GreytHR endpoint for any of them exists in `config.py` at all. The strip is defense-in-depth against data this codebase structurally never retrieves. One caveat: `pf_esi` is an unparsed raw blob from GreytHR's `/pf` endpoint — the name-based HC filter can't see inside it, so if that payload ever nested anything bank-shaped, it wouldn't be caught. Not independently verified against a live payload.

---

## Employee Information (17 tools)

Path: LLM tool call → `agent.py` schema/dispatch → `tool_calling_tools.py` (auth + filtering) → `tools.py` (MCP client) → `mcpservice/app/user_mcp/tools.py` → `mcpservice/app/greythr/employee_query.py` → GreytHR. The dict `tool_calling_tools.py` returns is exactly what the LLM sees — no further rendering layer in this path.

**GreytHR endpoints hit:**
- `GET /employee/v2/employees` — roster, paginated
- `GET /employee/v2/employees/lookup?q=` — exact-identifier lookup
- `GET /employee/v2/employees/{id}/categories` / `GET /employee/v2/employees/categories` (bulk) — department/designation/location + dynamic categories
- `GET /employee/v2/employees/{id}/org-tree` / `GET /employee/v2/employees/org-tree` (bulk) — manager chain, direct reports
- `GET /employee/v2/employees/{id}/pf`, `/visa`, `/families` — self-only, profile tool only
- No salary/bank/compensation endpoint exists in `config.py`.

| Tool | Arguments | Tool/API Calls | Fields Retrieved | Derived | Filtered | LLM-Visible |
|---|---|---|---|---|---|---|
| `get_employee_profile` | `employee_no` (required) | lookup/roster + categories + org-tree + pf/visa/families | employeeNo, name, designation, email, dateOfJoin, gender, dateOfBirth, yearsInJob, yearsInService, relevantExperience, prevExperience, probationPeriod, leftorg, all category pairs, org-tree manager chain, raw pf/visa/families blobs | employment_status (from leftorg), manager_email (2nd lookup) | ALLOW-LIST drops 12+ fields incl. official_email/gender/birthday/all dynamic categories · SELF-ONLY on pf_esi/visa_details/family_members | employee_id, name, designation, department, cost_centre, reporting_manager_id, joining_date, employment_status, office_location (+pf_esi/visa_details/family_members if self) |
| `search_employees` | name, employee_no, department, designation, work_location, reporting_manager, cost_center (all optional) | roster + bulk categories (+bulk org-tree only if reporting_manager given) | same roster fields as profile; department always; cost_centre/office_location only if asked; manager fields only if reporting_manager asked | employment_status | HC (no-op) · per-row AUTH (denied rows dropped, counted) | results[] (fields conditional on args) + denied_count |
| `get_reporting_hierarchy` | `employee_no` (required) | roster + categories + org-tree (single + bulk) | target department/cost_centre, ancestor employeeNo chain, direct-report rows | manager_chain_entries' designation/manager_id are hardcoded placeholders, never real | target_department/cost_centre/raw manager_chain retrieved then dropped; Employee-role self-lookup replaces whole result with manager/hod/ceo/founder summary only | normal: direct_reports, manager_chain_entries · self: {manager,hod,ceo,founder} |
| `get_management_status` | `employee_nos[]` (required) | roster + bulk org-tree | reporting_manager_id per row | is_manager, direct_report_count (tallied, not GreytHR-native) | auth only, no field filter | results{employee_no:{is_manager,direct_report_count}}, denied_count |
| `get_direct_report_management_status` | none (caller's own reports) | get_reporting_hierarchy(self) + get_management_status | direct_reports + management tally | manager_count (sum) | none | entries[], manager_count, total_direct_reports |
| `get_team_directory` | manager_no, department, min/max_tenure_years (optional) | roster + categories (dept only) + org-tree (manager_no scope only) | roster fields + department; manager fields ONLY if manager_no-scoped, never if department-scoped | tenure_years (computed, used to filter, then stripped) | scope auth · HC (no-op) · **total_count computed but dropped** before return | entries[] (fields conditional on scope) |
| `count_employees` | manager_no, department, has_manager, min/max_tenure_years | roster (+categories/org-tree as referenced) | whatever's referenced by filters | count = len(rows), Python-level not DB | scope auth only | count |
| `get_average_tenure` | manager_no, department (optional) | roster + tenure calc | joining_date | average_years, median_years, headcount | scope auth only | headcount, average_years, median_years |
| `get_department_average_tenure` | none (HR/Exec only) | roster, all departments | joining_date per row, grouped | per-dept headcount/average/median | role check only | departments{name:{headcount,average_years,median_years}} |
| `get_tenure_distribution` | manager_no, department (optional) | roster + tenure calc | joining_date | bucket labels 0-2/3-5/6-10/10+ | scope auth only | buckets{band:count} |
| `get_department_tenure_distribution` | none (HR/Exec only) | roster, all departments | joining_date, grouped | per-dept bucket counts | role check only | departments{name:{band:count}} |
| `get_department_gender_distribution` | none (HR/Exec only) | roster, all departments | gender per row | male/female/unspecified via startswith heuristic | role check only | departments{name:{male,female,unspecified}} |
| `list_departments` | none (HR/Exec only) | roster | department per row | headcount per department | role check only | departments[{name,headcount}] |
| `list_managers` | none (HR/Exec only) | roster + bulk org-tree | reporting_manager_id tally | direct_report_count per manager (filtered to >0) | role check only | managers[{employee_id,name,direct_report_count}] |
| `query_employees` | filters[], group_by, aggregate, sort, limit | fully conditional on referenced fields — any roster/category/org-tree field | whatever's referenced, incl. fields with no dedicated tool (shift, division, project_code...) | aggregate (count/avg/sum/min/max), total_matched, truncated (cap 50) | department/manager/employee_id filters resolved to authorized scope · HC only (no-op) · **no allow-list** — more permissive than get_employee_profile | results[] (any referenced field) or aggregate{} |
| `get_current_date` | none | none — local only | n/a | today's date | n/a | {today} |
| `calculate` | expression (required) | none — AST-restricted evaluator | n/a | the computed result | n/a | {result} or {error} |

**Schema claims not matched by implementation:**
- `get_employee_profile` claims shift/division/project-code/PMS-eligibility/claim-reviewer "are already in this result" — false, stripped by the allow-list.
- `search_employees` claims office_location and manager fields are always returned — false unless `work_location`/`reporting_manager` are themselves search arguments.
- `get_team_directory` makes the identical false claim; a department-scoped call never populates manager fields at all, and never populates office_location/cost_centre under any scope.
- `get_reporting_hierarchy`'s manager_chain_entries always carry hardcoded `designation:""` and `manager_id:null` — never real data, despite row-rendering code elsewhere implying real values were expected.

**API fields retrieved but never exposed to the LLM:**
- GreytHR's internal numeric `employeeId` (`_gid`) — used only to key sub-resource calls.
- `tenure_years` — computed everywhere for filtering/bucketing, never itself returned.
- `target_department`/`target_cost_centre`/raw `manager_chain` from get_reporting_hierarchy — used only for the internal `/authorize` call.
- `total_count` from get_team_directory's own mcpservice envelope — computed, then dropped by the return statement.
- official_email, gender, birthday, years_in_job/service, probation_period, manager_name/email, skip-level fields, all dynamic categories — dropped specifically from get_employee_profile (still visible via search/directory/query tools).

Also dead/unused: `EMPLOYEE_FIELD_CLASSIFICATION` in policies.py is never imported anywhere; `DEPARTMENT_HOD_MAP` is an empty dict (hod always null); CEO/FOUNDER are hardcoded constants, not derived from GreytHR.

---

## Leave (10 tools)

GET-only since 2026-09-18 — every write tool (apply/cancel/withdraw/approve/reject) was removed entirely, confirmed absent from schema and dispatch, no second exclusion filter needed.

**Tools:** `get_leave_balance`, `get_leave_history`, `get_team_leave_calendar`, `get_department_leave_calendar`, `get_leave_calendar`, `get_current_date` — all **live**. `get_leave_types`, `get_pending_team_leave_requests`, `get_holiday_calendar`, `get_leave_request_status` — all **stubs**.

**GreytHR endpoints hit (live tools):**
- `GET /leave/v2/employee/{employee_id}/years/{year}/balance` — get_leave_balance
- `GET /leave/v2/employee/{employee_id}/transactions` — get_leave_history
- `GET /leave/v2/employee/transactions` (bulk, paginated) — team/department calendar, and single-employee calendar via bypass
- `LEAVE_BALANCE_ALL_PATH` (bulk balance) exists as a confirmed-live path constant but is wired to zero tools.

| Tool | Arguments | Tool/API Calls | Fields Retrieved | Derived | Filtered | LLM-Visible |
|---|---|---|---|---|---|---|
| `get_leave_balance` | year (schema: required; impl defaults to current year), employee_no (optional) | balance endpoint, path-resolved gid | per entry: leaveTypeCategory, grant, availed, balance, applied | consumed = abs(availed) with warning log on negative; available/pending are **direct renames** of balance/applied, not arithmetic | none (no reason field on balance entries) | balances[{leave_type,year,granted,consumed,available,pending}] |
| `get_leave_history` | employee_no (optional) | transactions endpoint, defaults Jan 1–today (not exposed as an arg) | per entry: leaveTypeCategory.description (nested), fromDate, toDate, days, reason, cancelled, leaveTransactionType.description (nested) | status ∈ {cancelled, availed, pending}; days = abs(days), no warning log | SELF-ONLY reason stripped unless target == caller | history[{leave_type,start_date,end_date,status,days,reason*}] |
| `get_team_leave_calendar` | start_date, end_date (optional, default today+30d) | get_team_directory(manager_no=self, any depth) + bulk transactions endpoint | employeeId per group; same per-transaction fields as history — but leaveTypeCategory is a **raw numeric code** on this bulk endpoint, not a labeled description | same status/days logic; name attached from the directory roster | SELF-ONLY reason, decided per-entry by that entry's own owner | entries[{employee_no,name,leave_records:[{leave_type(code),start_date,end_date,status,days,reason*}]}] |
| `get_department_leave_calendar` | department (optional, HR/Exec only), start_date, end_date | same bulk endpoint, roster scoped by department or unscoped (org-wide) | same as team calendar | same + covered_count/total_count | SELF-ONLY reason per-entry | department, covered_count, total_count, entries[...] |
| `get_pending_team_leave_requests` | none | get_reporting_hierarchy (direct reports, one level only) then not_available() | none — stub | none | n/a | {"category":"NOT_AVAILABLE"} — name-attach is a no-op, no "requests" key ever exists |
| `get_leave_types` | none | not_available() | none — stub | none | n/a | {"category":"NOT_AVAILABLE"} |
| `get_leave_calendar` | start_date, end_date (required), employee_no (optional) | bypasses its own same-named stub; reuses the bulk transactions endpoint as a one-element list (fixed 2026-09-15) | same as team calendar, one employee | same status/days logic | SELF-ONLY reason if target≠self | employee_no, records[{leave_type,start_date,end_date,status,days,reason*}] — note key is "records" not "leave_records," and no name field |
| `get_holiday_calendar` | start_date, end_date (required), location (optional) | not_available() | none — stub | none | n/a | {"category":"NOT_AVAILABLE"} |
| `get_leave_request_status` | request_id (required) | not_available() | none — stub | none | n/a | always {"error":"no leave request found with that ID"} — the real NOT_AVAILABLE reason is masked, for every request_id |
| `get_current_date` | none | none — local only | n/a | today | n/a | {today} |

**Status classification (exact logic):**
```python
def _transaction_status(entry):
    if entry.get("cancelled"):
        return "cancelled"
    txn_type = (entry.get("leaveTransactionType") or {}).get("description", "")
    if txn_type.strip().lower() == "availed":
        return "availed"
    return "pending"  # fallback -- no confirmed-live "pending" string observed yet
```

**Schema claims not matched by implementation:**
- `get_leave_types`: "use this instead of guessing" — returns nothing, ever.
- `get_pending_team_leave_requests`: "each entry includes the employee's name" — stub, no entries exist.
- `get_leave_request_status`: implies a real per-request lookup — every call returns an identical generic not-found.
- Module docstring claims "sessions" and "posted date" are confirmed-live history fields — neither is ever read by the extraction code.

**API fields retrieved but never exposed to the LLM:**
- Balance response's `openingBalance`, `lapsed`, `deducted`, `encashed` — never read at all (not dropped, simply unused).
- Raw `cancelled` boolean and raw `leaveTransactionType.id`/`.description` — consumed only to derive the status string, never themselves returned.

---

## Attendance (18 registered — 12 live/stub, 5 dead)

5 write tools (validate/submit/withdraw/approve/reject_regularization_request) are still defined in schema and dispatch code, but structurally excluded from the model's enabled-tool list (`_PRODUCTION_EXCLUDED_TOOLS` in `graph.py`) — confirmed still true. At the mcpservice layer all 5 call `not_authorized()` unconditionally regardless. Dead in production either way.

**Live tools:** `get_daily_attendance`, `get_monthly_attendance`, `get_team_attendance`, `get_department_attendance_summary`, `get_attendance_status`, `get_swipe_details`, `get_attendance_history`, `get_working_hours`, `get_attendance_exceptions`, `get_shift_details`, `get_current_date`.
**Stubs:** `get_pending_team_regularization_requests`, `get_regularization_status` (schema-exposed, not excluded — but still a stub).
**Dead (excluded from production):** `validate_regularization_request`, `submit_regularization_request`, `withdraw_regularization_request`, `approve_regularization_request`, `reject_regularization_request`.

**GreytHR endpoints hit (live tools):**
- `GET /attendance/v2/employee/{employee_id}/muster?start=&end=` — backs all 8 single-employee tools (daily, status, swipe, history, hours, monthly, exceptions, shift) — one endpoint, 8 different slices of the same shape
- `GET /attendance/v2/employee/muster?start=&end=` (bulk, paginated) — get_team_attendance, get_department_attendance_summary
- `GET /employee/v2/employees` — roster, for employee_no↔gid resolution
- Unwired: `ATTENDANCE_SWIPES_PATH`, `ATTENDANCE_INSIGHTS_PATH`/`_ALL_PATH` exist as named constants, called by nothing.

| Tool | Arguments | Tool/API Calls | Fields Retrieved | Derived | Filtered | LLM-Visible |
|---|---|---|---|---|---|---|
| `get_daily_attendance` | date (required), employee_no (optional) | muster, single day (start=end=date) | attendanceDate, firstInTime, lastOutTime, actualWorkHrs, onLeave, holidayAbsent, dayType, absentReason | status (on_leave/holiday/weekend/absent/upcoming/present); work_hours (HH:MM → float) | none (target-scope gating only) | record{date,status,check_in,check_out,work_hours} |
| `get_monthly_attendance` | month YYYY-MM (required), employee_no (optional) | muster, full calendar month | same per-day fields, once per day | **summary is 100% computed here**: present_days/absent_days/upcoming_days (sums), missing_punches — GreytHR returns zero aggregate itself | none | summary{present_days,absent_days,upcoming_days,missing_punches}, records[...] |
| `get_team_attendance` | date (required), no employee_no (caller's own tree only) | get_team_directory(manager_no=self) + bulk muster | per employee: same muster fields (only status kept per entry) | status per employee; aggregate summary counts (Python counter); name attached from directory | none | summary{status counts}, entries[{employee_no,status,error,name}] |
| `get_department_attendance_summary` | date (required), department (optional, HR/Exec only) | get_team_directory(department) + bulk muster | same as get_team_attendance | same + covered_count/total_count | role-gate only (non-HR/Exec denied entirely) | summary, entries, covered_count, total_count |
| `get_attendance_status` | date (required), employee_no (optional) | internally calls get_daily (same muster call) | same muster fields, only status surfaced | status only | check_in/check_out/work_hours computed internally then discarded before this tool's envelope | date, status |
| `get_swipe_details` | date (required), employee_no (optional) | internally calls get_daily (same muster call) | firstInTime, lastOutTime | none (renamed, not computed) | status/work_hours computed internally then discarded | date, check_in, check_out |
| `get_attendance_history` | start_date, end_date (required), employee_no (optional) | muster, full range | per-day fields across range | status + work_hours per day | none | records[{date,status,check_in,check_out,work_hours}] |
| `get_working_hours` | start_date, end_date (required), employee_no (optional) | muster, full range | actualWorkHrs per day | **working_hours is computed**: HH:MM parsed to float, 0.0 default; total_working_hours = sum over range — GreytHR never returns a range total | none | daily[{date,working_hours}], total_working_hours |
| `get_attendance_exceptions` | start_date, end_date (required), employee_no (optional) | muster, full range | per-day summary.attendanceDate + top-level per-day exceptions array (sibling of summary) | **none** — exception classification is entirely GreytHR-provided; this code only filters to days where GreytHR's own exceptions field is truthy and passes it through verbatim | none | exceptions[{date,details:[GreytHR's raw array]}] |
| `get_shift_details` | date (required), employee_no (optional) | muster, single day | nested summary.shift.{name,startTime,endTime} | renamed only: name→shift_name, startTime→start_time, endTime→end_time | none | date, shift{shift_name,start_time,end_time} |
| `get_pending_team_regularization_requests` | none | get_reporting_hierarchy then not_available() | none — stub | none | n/a | {"category":"NOT_AVAILABLE"} |
| `get_regularization_status` | request_id (required) | not_available() | none — stub | none | n/a (ownership-check code in tool_calling_tools.py is dead — unreachable since category never equals SUCCESS) | always {"error":"no regularization request found with that ID"} |
| `get_current_date` | none | none — local only | n/a | today | n/a | {today} |

**Schema claims not matched by implementation:**
- `get_regularization_status`'s schema promises "status and details... within your authorized scope" — the underlying tool is an unconditional stub; the scope-check code that would run on real data is unreachable.
- `get_pending_team_regularization_requests` schema references approve/reject tools that are themselves excluded from production — doubly unreachable.
- The attendance_query module's own docstring undercounts the stub set ("team-wide view, pending requests, regularization status") — team-wide view is actually live; the real stub set is the pending-requests tool plus regularization status/request lookups.
- `get_attendance_exceptions`'s schema names specific categories (absent, missing check-in/out, incomplete attendance, minimum-hours) as if independently validated here — in reality this code does zero classification of its own; it only passes through whatever GreytHR's own exceptions array contains.

**API fields retrieved but never exposed to the LLM:**
- Within get_attendance_status: check_in/check_out/work_hours (computed via the shared daily-record call, then dropped).
- Within get_swipe_details: status/work_hours (same shared-call pattern, dropped).
- `agent.py`'s `_authorize()` response's `allowed_fields` key — always None, never read anywhere in this domain.

---

*Compiled from three independent read-only traces (one per domain), each reading `tool_registry.yaml`, every layer of that domain's agent code, and the corresponding `mcpservice`/GreytHR query module in full. No files were modified during this audit. Where a schema/docstring claim could not be confirmed against the current implementation, it is flagged above rather than assumed.*
