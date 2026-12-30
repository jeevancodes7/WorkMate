"""The Employee Information Agent's tools: check who may see the record, fetch it, and drop the fields nobody
may see."""
from __future__ import annotations

import asyncio
from datetime import date
from typing import Any, Awaitable, Callable, Optional

from app.agents.employee import tools as raw_tools
from app.agents.employee.policies import CEO, DEPARTMENT_HOD_MAP, FOUNDER, HIGHLY_CONFIDENTIAL_FIELDS
from app.agents.shared import access
from app.agents.shared.access import Caller
from app.agents.shared.mcp_client import MCPServiceError
from security.keycloak_integration.authorization import EMPLOYEE_DATA_ALLOWED_FIELDS

# PF/ESI, visa and family details: only ever shown to the person themselves.
_SELF_ONLY_FIELDS = {"pf_esi", "visa_details", "family_members"}
_NO_DATA = {"error": "employee data is currently unavailable"}
_COULD_NOT_VERIFY_MESSAGE = "I couldn't verify this right now -- please try again in a moment."


def _without_confidential(rows: list[dict]) -> list[dict]:
    """Pay and bank fields are never shown to anyone, whatever their role."""
    return [{k: v for k, v in row.items() if k not in HIGHLY_CONFIDENTIAL_FIELDS} for row in rows]


# --- Who the caller may see -------------------------------------------------

def _sees_everyone(caller: Caller) -> bool:
    return caller.get("role") in access.ORG_WIDE_ROLES


async def _fetch_hierarchy_context_or_raise(target: str, token: Optional[str]) -> Optional[dict]:
    """Raises if the lookup fails, so the user can be told to retry rather than
    that they aren't allowed."""
    return access.shape_hierarchy(await raw_tools.get_reporting_hierarchy(target, token=token))


async def _authorize_target(target: str, caller: Caller, token: Optional[str]) -> dict:
    if target == caller["employee_id"] or _sees_everyone(caller):
        return {"claims": {}, "allowed": True, "allowed_fields": sorted(EMPLOYEE_DATA_ALLOWED_FIELDS), "record": None}
    try:
        hierarchy_context = await _fetch_hierarchy_context_or_raise(target, token)
    except MCPServiceError:
        return {"claims": {}, "allowed": False, "allowed_fields": None, "record": None, "verification_failed": True}
    return await access.authorize(target, hierarchy_context, token)


def _denial_message(auth: dict, default: str = "not authorized to access this employee's information") -> str:
    return _COULD_NOT_VERIFY_MESSAGE if auth.get("verification_failed") else default


async def _visible(targets: list[str], caller: Caller, token: Optional[str]) -> set[str]:
    """Which of these people the caller may see, with one lookup for all of them."""
    if _sees_everyone(caller):
        return set(targets)
    others = [t for t in targets if t != caller["employee_id"]]
    visible = set(targets) - set(others)
    if not others:
        return visible
    try:
        contexts = (await access.get_bulk_hierarchy_context(others, token=token)).get("results", {})
    except MCPServiceError:
        return visible

    async def _allowed(target: str) -> bool:
        context = contexts.get(target.strip().upper())
        return context is not None and bool((await access.authorize(target, context, token)).get("allowed"))

    answers = await asyncio.gather(*(_allowed(t) for t in others))
    return visible | {t for t, allowed in zip(others, answers) if allowed}


async def _resolve_team_scope(
    caller: Caller, token: Optional[str], manager_no: Optional[str], department: Optional[str],
) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """(manager_no, department, error): the people a team or department question may cover. With nothing named,
    that is the whole company for HR and executives, and the caller's own team for everyone else."""
    if manager_no:
        target = manager_no.strip().upper()
        auth = await _authorize_target(target, caller, token)
        if not auth.get("allowed"):
            return None, None, _denial_message(auth, default="not authorized to access this team's information")
        return target, None, None
    if department:
        department, allowed = access.resolve_department_scope(caller["role"], department)
        if not allowed:
            return None, None, "not authorized to query by department name -- ask about your own team instead"
        return None, department, None
    return (None if _sees_everyone(caller) else caller["employee_id"]), None, None


# --- One person -------------------------------------------------------------

async def get_employee_profile(employee_no: str, *, caller: Caller, token: Optional[str]) -> dict:
    target = employee_no.strip().upper()
    auth = await _authorize_target(target, caller, token)
    if not auth.get("allowed"):
        return {"error": _denial_message(auth)}
    try:
        result = await raw_tools.get_employee_profile(target, token=token)
    except MCPServiceError:
        return _NO_DATA
    if not result.get("profile"):
        return {"error": "no employee found with that employee number"}

    profile = _without_confidential([result["profile"]])[0]
    allowed_fields = auth.get("allowed_fields")
    is_self = target == caller["employee_id"].strip().upper()
    return {"profile": {k: v for k, v in profile.items()
                        if (allowed_fields is None or k in allowed_fields) and (is_self or k not in _SELF_ONLY_FIELDS)},
            "last_synced_at": result.get("last_synced_at")}


def _name_only(person: Optional[dict]) -> Optional[dict]:
    return {"employee_id": person["employee_id"], "name": person["name"]} if person else None


async def get_reporting_hierarchy(employee_no: str, *, caller: Caller, token: Optional[str]) -> dict:
    target = employee_no.strip().upper()
    auth = await _authorize_target(target, caller, token)
    if not auth.get("allowed"):
        return {"error": _denial_message(auth)}
    try:
        result = await raw_tools.get_reporting_hierarchy(target, token=token)
    except MCPServiceError:
        return _NO_DATA

    managers = result.get("manager_chain_entries", [])
    if caller["role"] == "employee" and target == caller["employee_id"]:
        # A plain employee gets only these names, not the full chain (see policies.py).
        hod = DEPARTMENT_HOD_MAP.get(result.get("target_department") or caller.get("department") or "")
        return {"manager": _name_only(managers[0] if managers else None), "hod": _name_only(hod),
                "ceo": _name_only(CEO), "founder": _name_only(FOUNDER)}
    return {"direct_reports": _without_confidential(result.get("direct_reports", [])),
            "manager_chain_entries": _without_confidential(managers), "last_synced_at": result.get("last_synced_at")}


# --- Several people ---------------------------------------------------------

async def search_employees(
    *, caller: Caller, token: Optional[str],
    name: Optional[str] = None, employee_no: Optional[str] = None, department: Optional[str] = None,
    designation: Optional[str] = None, work_location: Optional[str] = None,
    reporting_manager: Optional[str] = None, cost_center: Optional[str] = None,
) -> dict:
    """Only people the caller may see are returned: that someone exists is itself information."""
    try:
        result = await raw_tools.search_employees(
            token=token, name=name, employee_no=employee_no, department=department,
            designation=designation, work_location=work_location,
            reporting_manager=reporting_manager, cost_center=cost_center,
        )
    except MCPServiceError:
        return {"error": "employee search is currently unavailable"}
    rows = result.get("results", [])
    visible = await _visible([r["employee_id"] for r in rows if r.get("employee_id")], caller, token)
    kept = [r for r in rows if not r.get("employee_id") or r["employee_id"] in visible]
    return {"results": _without_confidential(kept), "denied_count": len(rows) - len(kept),
            "last_synced_at": result.get("last_synced_at")}


async def get_management_status(employee_nos: list[str], *, caller: Caller, token: Optional[str]) -> dict:
    targets = [e.strip().upper() for e in dict.fromkeys(employee_nos) if e and e.strip()]
    visible = await _visible(targets, caller, token)
    kept = [t for t in targets if t in visible]
    result: dict = {}
    if kept:
        try:
            result = await raw_tools.get_management_status(kept, token=token)
        except MCPServiceError:
            return _NO_DATA
    return {"results": result.get("results", {}), "denied_count": len(targets) - len(kept),
            "last_synced_at": result.get("last_synced_at")}


async def get_direct_report_management_status(*, caller: Caller, token: Optional[str]) -> dict:
    """Which of the caller's own direct reports are managers themselves."""
    try:
        hierarchy = await raw_tools.get_reporting_hierarchy(caller["employee_id"], token=token)
        names = {r["employee_id"]: r.get("name") for r in hierarchy.get("direct_reports", [])}
        status = await raw_tools.get_management_status(list(names), token=token) if names else hierarchy
    except MCPServiceError:
        return _NO_DATA
    results = status.get("results", {}) if names else {}
    return {
        "entries": [{"employee_id": no, "name": names.get(no), **info} for no, info in results.items()],
        "manager_count": sum(1 for info in results.values() if info.get("is_manager")),
        "total_direct_reports": len(names), "last_synced_at": status.get("last_synced_at"),
    }


# --- A team or department ---------------------------------------------------

async def _for_team(
    caller: Caller, token: Optional[str], manager_no: Optional[str], department: Optional[str],
    lookup: Callable[..., Awaitable[dict]], what: str, fields: tuple[str, ...], **filters: Any,
) -> dict:
    manager_no, department, error = await _resolve_team_scope(caller, token, manager_no, department)
    if error:
        return {"error": error}
    try:
        result = await lookup(token=token, manager_no=manager_no, department=department, **filters)
    except MCPServiceError:
        return {"error": f"{what} is currently unavailable"}
    return {f: result.get(f) for f in (*fields, "last_synced_at")}


async def get_team_directory(
    *, caller: Caller, token: Optional[str],
    manager_no: Optional[str] = None, department: Optional[str] = None,
    min_tenure_years: Optional[float] = None, max_tenure_years: Optional[float] = None,
) -> dict:
    result = await _for_team(
        caller, token, manager_no, department, raw_tools.get_team_directory, "team directory", ("entries",),
        min_tenure_years=min_tenure_years, max_tenure_years=max_tenure_years)
    return result if "error" in result else {**result, "entries": _without_confidential(result["entries"] or [])}


async def count_employees(
    *, caller: Caller, token: Optional[str],
    manager_no: Optional[str] = None, department: Optional[str] = None, has_manager: Optional[bool] = None,
    min_tenure_years: Optional[float] = None, max_tenure_years: Optional[float] = None,
) -> dict:
    return await _for_team(
        caller, token, manager_no, department, raw_tools.count_employees, "employee count", ("count",),
        has_manager=has_manager, min_tenure_years=min_tenure_years, max_tenure_years=max_tenure_years)


async def get_average_tenure(
    *, caller: Caller, token: Optional[str], manager_no: Optional[str] = None, department: Optional[str] = None,
) -> dict:
    return await _for_team(caller, token, manager_no, department, raw_tools.get_average_tenure, "average tenure",
                           ("headcount", "average_years", "median_years"))


async def get_tenure_distribution(
    *, caller: Caller, token: Optional[str], manager_no: Optional[str] = None, department: Optional[str] = None,
) -> dict:
    return await _for_team(caller, token, manager_no, department, raw_tools.get_tenure_distribution,
                           "tenure distribution", ("buckets",))


# --- The whole company (HR and executives) ----------------------------------

async def _company_wide(
    caller: Caller, token: Optional[str], lookup: Callable[..., Awaitable[dict]], field: str, *, view: str, what: str,
) -> dict:
    if not _sees_everyone(caller):
        return {"error": f"not authorized to view the full {view} -- ask about your own team or department"}
    try:
        result = await lookup(token=token)
    except MCPServiceError:
        return {"error": f"{what} is currently unavailable"}
    return {field: result.get(field), "last_synced_at": result.get("last_synced_at")}


async def get_department_average_tenure(*, caller: Caller, token: Optional[str]) -> dict:
    return await _company_wide(caller, token, raw_tools.get_department_average_tenure, "departments",
                               view="department breakdown", what="department average tenure")


async def get_department_tenure_distribution(*, caller: Caller, token: Optional[str]) -> dict:
    return await _company_wide(caller, token, raw_tools.get_department_tenure_distribution, "departments",
                               view="department breakdown", what="department tenure distribution")


async def get_department_gender_distribution(*, caller: Caller, token: Optional[str]) -> dict:
    return await _company_wide(caller, token, raw_tools.get_department_gender_distribution, "departments",
                               view="department breakdown", what="department gender distribution")


async def list_departments(*, caller: Caller, token: Optional[str]) -> dict:
    return await _company_wide(caller, token, raw_tools.list_departments, "departments",
                               view="department list", what="department list")


async def list_managers(*, caller: Caller, token: Optional[str]) -> dict:
    return await _company_wide(caller, token, raw_tools.list_managers, "managers",
                               view="list of managers", what="the list of managers")


# --- Anything else ----------------------------------------------------------

def _joining_year_as_dates(condition: dict) -> list[dict]:
    """The HR system holds joining_date, not a joining year."""
    year, operator = str(condition.get("value")), condition.get("operator") or "eq"
    if condition.get("field") != "joining_year" or not (year.isdigit() and len(year) == 4):
        return [condition]
    first, last = f"{year}-01-01", f"{year}-12-31"
    bounds = {"eq": [("gte", first), ("lte", last)], "gt": [("gt", last)], "gte": [("gte", first)],
              "lt": [("lt", first)], "lte": [("lte", last)]}.get(operator)
    return [{"field": "joining_date", "operator": o, "value": v} for o, v in bounds] if bounds else [condition]


def _condition_on(filters: list[dict], field: str, *operators: str) -> Optional[dict]:
    return next((f for f in filters if f.get("field") == field and f.get("operator", "eq") in operators), None)


async def query_employees(
    *, caller: Caller, token: Optional[str],
    filters: Optional[list[dict]] = None, group_by: Optional[str] = None,
    aggregate: Optional[dict] = None, sort: Optional[dict] = None, limit: Optional[int] = None,
    fields: Optional[list[str]] = None,
) -> dict:
    filters = [c for f in filters or [] for c in _joining_year_as_dates(f)]
    person = _condition_on(filters, "employee_id", "eq")
    if person:
        auth = await _authorize_target(str(person.get("value", "")).strip().upper(), caller, token)
        if not auth.get("allowed"):
            return {"error": _denial_message(auth)}

    # A department or manager named by the LLM is only a request. The checked scope takes its place.
    department = _condition_on(filters, "department", "eq", "contains")
    manager = _condition_on(filters, "reporting_manager_id", "eq")
    manager_no, department_name, error = await _resolve_team_scope(
        caller, token, manager.get("value") if manager else None, department.get("value") if department else None)
    if error:
        return {"error": error}
    try:
        result = await raw_tools.query_employees(
            token=token, manager_no=manager_no, department=department_name,
            filters=[f for f in filters if f is not department and f is not manager],
            group_by=group_by, aggregate=aggregate, sort=sort, limit=limit)
    except MCPServiceError:
        return {"error": "employee query is currently unavailable"}

    if isinstance(result.get("results"), list):
        rows = _without_confidential(result["results"])
        if fields:
            rows = [{k: v for k, v in row.items() if k in {"employee_id", "name", *fields}} for row in rows]
        result = {**result, "results": rows}
        if not rows:
            result["note"] = "No employee matched. This is not an authorization denial."
    return result


def get_current_date() -> dict:
    return {"today": date.today().isoformat()}
