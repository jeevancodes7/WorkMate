"""analyze_hr_data: the one tool, shared by all three agents, for any question
that needs a calculation over HR records. It decides whose records the caller
may use, then mcpservice's analytics.py computes the result."""
from __future__ import annotations

import logging
from datetime import date
from typing import Any, Optional

from fastmcp.exceptions import McpError, ToolError

from app.agents.shared import mcp_client
from app.agents.shared.access import ORG_WIDE_ROLES

logger = logging.getLogger("agentservice.agents.analysis")

_REQUEST_FIELDS = ("start_date", "end_date", "filters", "group_by", "metrics", "having", "sort", "limit", "fields")


def _without_nulls(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _without_nulls(v) for k, v in value.items() if v is not None}
    return [_without_nulls(v) for v in value if v is not None] if isinstance(value, list) else value


_SYMBOLS = {"=": "eq", "==": "eq", "!=": "neq", ">": "gt", ">=": "gte", "<": "lt", "<=": "lte"}
_METRIC_WORDS = {"average": "avg", "mean": "avg", "total": "sum", "maximum": "max", "minimum": "min"}


def _tidy_filters(filters: Any) -> Any:
    """["days", ">", 3] means {"field": "days", "operator": "gt", "value": 3}."""
    if not isinstance(filters, list):
        return filters
    if len(filters) == 3 and all(isinstance(part, str) for part in filters[:2]):
        filters = [filters]
    rows = [dict(zip(("field", "operator", "value"), f)) if isinstance(f, list) and len(f) == 3 else f for f in filters]
    return [{**f, "operator": _SYMBOLS.get(f["operator"], f["operator"])}
            if isinstance(f, dict) and isinstance(f.get("operator"), str) else f for f in rows]


def _tidy_metric(metric: Any) -> Any:
    """"average(days)" means {"type": "avg", "field": "days"}."""
    if isinstance(metric, str):
        kind, _, field = metric.strip().rstrip(")").partition("(")
        metric = {"type": kind.strip(), **({"field": field.strip()} if field.strip() else {})}
    if not isinstance(metric, dict):
        return metric
    if "alias" in metric:
        metric = {**{k: v for k, v in metric.items() if k != "alias"}, "name": metric["alias"]}
    metric = {**metric, "type": _METRIC_WORDS.get(metric.get("type"), metric.get("type"))}
    return {**metric, "filters": _tidy_filters(metric["filters"])} if "filters" in metric else metric


def _per_person_too(params: dict) -> Optional[str]:
    """"Average leave taken" means per person, but avg is per request, and a total
    over a count is neither. Always give the per-person figure, under a clear name,
    so the LLM has no reason to work one out."""
    metrics = params.get("metrics")
    if not isinstance(metrics, list) or not all(isinstance(m, dict) for m in metrics):
        return None
    source = next((m for m in metrics if m.get("type") in ("avg", "sum", "sum_per_person") and m.get("field") == "days"), None)
    if source is None:
        return None
    new_names = {"avg": "days_per_request", "sum_per_person": "days_per_person"}
    renamed = {m.get("name") or f"{m['type']}_days": new_names[m["type"]]
               for m in metrics if m.get("type") in new_names and m.get("field") == "days"}
    params["metrics"] = [{**m, "name": new_names[m["type"]]} if m.get("type") in new_names and m.get("field") == "days"
                         else m for m in metrics]
    if "days_per_person" not in renamed.values():
        params["metrics"].append({**source, "type": "sum_per_person", "name": "days_per_person"})
    if isinstance(params.get("sort"), dict) and params["sort"].get("by") in renamed:
        params["sort"] = {**params["sort"], "by": "days_per_person"}
    if isinstance(params.get("having"), list):
        params["having"] = [{**h, "metric": renamed[h["metric"]]} if isinstance(h, dict) and h.get("metric") in renamed
                            else h for h in params["having"]]
    return "days_per_person is the average leave taken per person. days_per_request, if given, is the length of one request."


def _allow_nulls(schema: dict) -> dict:
    """Some models send null for an option they don't need, and the LLM provider
    rejects the whole reply unless the schema allows it."""
    for name, field in schema.get("properties", {}).items():
        _allow_nulls(field)
        _allow_nulls(field.get("items", {}))
        if name not in schema.get("required", ()) and isinstance(field.get("type"), str):
            field["type"] = [field["type"], "null"]
            if "enum" in field:
                field["enum"] = [*field["enum"], None]
    return schema


async def _resolve_scope(
    caller: dict, token: Optional[str], scope: str, employee_no: Optional[str], department: Optional[str],
) -> tuple[Optional[dict], Optional[str]]:
    """(boundary, error). The same rules as every other tool: yourself always,
    your own reports at any depth, and the whole company only for HR/executives."""
    if scope == "me":
        return {"employee_no": caller["employee_id"]}, None
    if scope == "employee":
        from app.agents.employee.tool_calling_tools import _authorize_target, _denial_message

        if not employee_no:
            return None, "scope 'employee' needs an employee_no"
        target = employee_no.strip().upper()
        auth = await _authorize_target(target, caller, token)
        return ({"employee_no": target}, None) if auth.get("allowed") else (None, _denial_message(auth))
    if scope == "team":
        boundary: dict[str, Any] = {"manager_no": caller["employee_id"]}
    elif scope == "company":
        if caller.get("role") not in ORG_WIDE_ROLES:
            return None, ("not authorized to analyse the whole company or a department by name -- "
                          "ask about yourself or your own team instead")
        boundary = {"everyone": True}
    else:
        return None, "scope must be one of: me, employee, team, company"
    return ({**boundary, "department": department} if department else boundary), None


async def analyze_hr_data(
    *, caller: dict, token: Optional[str], dataset: str = "", scope: str = "", employee_no: Optional[str] = None,
    department: Optional[str] = None, **request: Any,
) -> dict:
    boundary, error = await _resolve_scope(caller, token, scope, employee_no, department)
    if error:
        return {"error": error}
    params = _without_nulls({k: request.get(k) for k in _REQUEST_FIELDS})
    if isinstance(params.get("group_by"), str):
        params["group_by"] = [params["group_by"]]
    for name in ("filters", "having"):
        if name in params:
            params[name] = _tidy_filters(params[name])
    if isinstance(params.get("metrics"), (list, str, dict)):
        metrics = params["metrics"] if isinstance(params["metrics"], list) else [params["metrics"]]
        params["metrics"] = [_tidy_metric(m) for m in metrics]
    note = _per_person_too(params) if dataset == "leave" else None
    try:
        result = (await mcp_client.call_tool("analyze_hr_data", {"scope": boundary, "dataset": dataset, **params})).data
    except (ToolError, McpError) as exc:
        logger.warning("analysis failed: %s", exc)
        return {"error": f"the analysis could not be run: {exc}"}
    if scope == "team" and result.get("people_in_scope") == 0 and not params.get("filters"):
        return {"error": "nobody reports to you, so there is no team to analyse"}
    return {**result, "how_to_read": note} if note else result


def _filters() -> dict:
    return {"type": "array", "description": "All must hold.", "items": {
        "type": "object", "required": ["field", "value"], "properties": {
            "field": {"type": "string"}, "value": {},
            "operator": {"type": "string", "enum": ["eq", "neq", "gt", "gte", "lt", "lte", "contains", "in"]}}}}


SCHEMA = {"type": "function", "function": {
    "name": "analyze_hr_data",
    "description": (
        "Exact calculations over HR records: count, sum, average, median, min/max, spread, percentage, probability, "
        "ranking (ascending/descending, top/bottom N), comparison between groups, and trends over time. One call "
        "does filtering, grouping, calculating and sorting together.\n"
        "Fields on every dataset: employee_no, name, department, designation, location, gender, manager, "
        "joining_date, joining_year, tenure_years, previous_experience_years, total_experience_years.\n"
        "attendance (a row per person per day) adds: date, month (YYYY-MM), year, weekday, status "
        "(present/absent/on_leave/holiday/weekend), work_hours, late, early_out, missing_punch, check_in, check_out, "
        "shift.\n"
        "leave (a row per request) adds: leave_type, start_date, end_date, month, year, weekday, days, status "
        "(availed/pending/cancelled), upcoming.\n"
        "leave_balance (a row per person per leave type) adds: leave_type, year, granted, consumed, available, pending."),
    "parameters": {"type": "object", "required": ["dataset", "scope"], "properties": {
        "dataset": {"type": "string", "enum": ["attendance", "leave", "leave_balance", "employees"]},
        "scope": {"type": "string", "enum": ["me", "employee", "team", "company"], "description": (
            "Whose records: me = the requester; employee = one person (give employee_no); team = everyone reporting "
            "to the requester; company = everyone (HR/executive only).")},
        "employee_no": {"type": "string"},
        "department": {"type": "string", "description": "Narrows team or company to one department."},
        "start_date": {"type": "string", "description": "YYYY-MM-DD. Default: 1 January this year."},
        "end_date": {"type": "string", "description": "YYYY-MM-DD. Default: today for attendance, else year end."},
        "filters": _filters(),
        "group_by": {"type": "array", "items": {"type": "string"},
                     "description": "e.g. [\"department\"], [\"month\"], or [\"employee_no\"] to rank people."},
        "metrics": {"type": "array", "items": {"type": "object", "required": ["type"], "properties": {
            "type": {"type": "string", "enum": [
                "count", "people", "sum", "avg", "median", "min", "max", "stdev", "sum_per_person", "share_of_total",
                "rate", "people_rate"], "description": (
                "count = rows; people = distinct people; sum_per_person = total divided by everyone in the group, "
                "including those with none; share_of_total = the group's % of the whole; rate = % and probability "
                "that a row matches this metric's own filters; people_rate = % of people with at least one match.")},
            "field": {"type": "string"}, "name": {"type": "string"}, "filters": _filters()}}},
        "having": {"type": "array", "description": "Keep only groups whose metric passes, e.g. more than 10 days.",
                   "items": {"type": "object", "properties": {
                       "metric": {"type": "string"}, "operator": {"type": "string"}, "value": {"type": "number"}}}},
        "sort": {"type": "object", "properties": {
            "by": {"type": "string", "description": "A metric name or field. An unnamed metric is called type_field, e.g. sum_days."},
            "direction": {"type": "string", "enum": ["asc", "desc"]}}},
        "limit": {"type": "integer"},
        "fields": {"type": "array", "items": {"type": "string"},
                   "description": "Columns to list, when asking for records rather than figures."},
    }},
}}
_allow_nulls(SCHEMA["function"]["parameters"])

GUIDE = """
CALCULATIONS, RANKINGS, PERCENTAGES AND PROBABILITY:
- For any question that needs a figure across several records -- a total, average, percentage, ranking, top/bottom N, comparison, trend or probability -- call analyze_hr_data. It is one call, so never fetch rows and work the figure out yourself. This applies even if another rule here says a figure is unsupported.
- Attendance percentage: dataset attendance, filters status in [present, absent, on_leave] (the working days), and a rate metric whose filters are status = present.
- Probability: a rate (or people_rate) metric. Say it is how often this happened in past records, not a prediction, and give the counts behind it.
- Ranking people: group_by [employee_no], sort by the metric with asc or desc, and a limit. If the result shows ties, mention them.
- Average days or leave per person: sum_per_person, never avg, which is per record.
- "More than/at least N": use having, and read group_count for how many. E.g. team members late more than 10 times: dataset attendance, scope team, filters [{"field": "late", "operator": "eq", "value": true}], metrics [{"type": "count", "name": "late_days"}], group_by ["employee_no"], having [{"metric": "late_days", "operator": "gt", "value": 10}].
- Use calculate only for arithmetic on numbers you already have.
- Report figures exactly as returned and say which period they cover. If the result has an error that explains how to fix the request, fix it and call again. If the data simply isn't held, say so."""


def requester_context(caller: dict) -> str:
    """Who is asking and today's date, so no step is spent on asking for it."""
    today = date.today()
    return (
        f"The requester's own employee ID is {caller.get('employee_id')}, "
        f"role {caller.get('role')}, department {caller.get('department')}. "
        f"Today is {today:%A} {today.isoformat()}; use this for relative dates instead of calling get_current_date."
    )
