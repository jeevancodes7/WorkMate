"""Everyone in the company as plain rows, plus the filtering that every employee tool uses."""
from __future__ import annotations

from datetime import date
from typing import Any, Optional

from app.greythr.client import SyntheticHRClient
from app.greythr.config import BULK_CATEGORIES_PATH, BULK_ORG_TREE_PATH, EMPLOYEES_PATH

_ROSTER_FIELDS = {
    "employeeNo": "employee_id", "name": "name", "designation": "designation", "email": "official_email",
    "dateOfJoin": "joining_date", "gender": "gender", "dateOfBirth": "birthday", "yearsInJob": "years_in_job",
    "yearsInService": "years_in_service", "relevantExperience": "relevant_experience",
    "prevExperience": "prev_experience", "probationPeriod": "probation_period",
}
_CATEGORY_NAMES = {"Cost Center": "cost_centre", "Work Location": "office_location"}
_MANAGER_FIELDS = {
    "reporting_manager_id", "manager_name", "skip_level_manager_id", "skip_level_manager_name", "has_manager"}
_NUMERIC_FIELDS = {
    "years_in_job", "years_in_service", "relevant_experience", "prev_experience", "probation_period", "tenure_years"}


_ROSTER_COLUMNS = {*_ROSTER_FIELDS.values(), "employment_status"}
# Mentioning any other field in a question brings the work details with it.
_BASIC_FIELDS = (_ROSTER_COLUMNS - {"designation"}) | {"tenure_years", None}


def same_id(value: Optional[str]) -> str:
    return (value or "").strip().upper()


def _roster_row(raw: dict) -> dict:
    row: dict[str, Any] = {"_gid": raw.get("employeeId"), **{new: raw.get(old) for old, new in _ROSTER_FIELDS.items()}}
    row["employment_status"] = "inactive" if raw.get("leftorg") else "active"
    row["birthday"] = (row["birthday"] or "")[5:10] or None  # month and day only
    joined = row["joining_date"]
    row["tenure_years"] = (date.today() - date.fromisoformat(joined[:10])).days / 365.25 if joined else None
    return row


async def fetch_roster(client: SyntheticHRClient) -> list[dict]:
    """The basic row of every employee, without categories or managers."""
    raw = await client.single_flight.run(("roster",), lambda: client.get_paginated(EMPLOYEES_PATH))
    return [_roster_row(r) for r in raw]


async def load_people(client: SyntheticHRClient) -> list[dict]:
    """Every employee with department, location, cost centre and managers filled in.
    `_managers` is the chain of rows above them, direct manager first."""
    rows = await fetch_roster(client)
    categories = await client.single_flight.run(
        ("bulk_categories",), lambda: client.get_paginated(BULK_CATEGORIES_PATH))
    org_tree = await client.single_flight.run(("bulk_org_tree",), lambda: client.get_paginated(BULK_ORG_TREE_PATH))
    by_gid = {r["_gid"]: r for r in rows}

    for row in rows:
        row.update(department=None, _managers=[])
    for entry in categories:
        if entry["employeeId"] in by_gid:
            for c in entry.get("categoryList", []):
                name = _CATEGORY_NAMES.get(c["categoryDesc"], c["categoryDesc"].lower().replace(" ", "_"))
                by_gid[entry["employeeId"]][name] = c["valueDesc"]
    for entry in org_tree:
        if entry["employeeId"] in by_gid:
            chain = [by_gid[gid] for gid in entry.get("orgtree") or [] if gid in by_gid]
            by_gid[entry["employeeId"]]["_managers"] = chain
    for row in rows:
        manager, skip = (*row["_managers"][:2], None, None)[:2]
        row["reporting_manager_id"] = manager["employee_id"] if manager else None
        row["manager_name"] = manager["name"] if manager else None
        row["skip_level_manager_id"] = skip["employee_id"] if skip else None
        row["skip_level_manager_name"] = skip["name"] if skip else None
        row["has_manager"] = manager is not None
    return rows


def find(rows: list[dict], employee_no: str) -> Optional[dict]:
    return next((r for r in rows if same_id(r["employee_id"]) == same_id(employee_no)), None)


async def people_in_scope(
    client: SyntheticHRClient, *, manager_no: Optional[str] = None, department: Optional[str] = None,
    filters: Optional[list[dict]] = None,
) -> list[dict]:
    """`manager_no` and `department` are the boundary the caller is authorized for, so they come first.
    `manager_no` means everyone below that manager, at any level."""
    rows = await load_people(client)
    if department is not None:
        rows = [r for r in rows if (r["department"] or "").strip().lower() == department.strip().lower()]
    if manager_no is not None:
        rows = [r for r in rows if any(same_id(m["employee_id"]) == same_id(manager_no) for m in r["_managers"])]
    if not any(f.get("field") == "employment_status" for f in filters or []):
        rows = [r for r in rows if r["employment_status"] == "active"]
    return apply_filters(rows, filters)


def shown(row: dict, mentioned: set = frozenset(), *, details: bool = False, managers: bool = False) -> dict:
    """The fields to send back. Work details (department, location, ...) and managers are added only when asked
    for or mentioned, to keep long lists short."""
    managers = managers or bool(mentioned & _MANAGER_FIELDS)
    details = details or bool(mentioned - _BASIC_FIELDS - _MANAGER_FIELDS)
    return {k: v for k, v in row.items() if k in _ROSTER_COLUMNS
            or (k in _MANAGER_FIELDS and managers)
            or (details and not k.startswith("_") and k not in _MANAGER_FIELDS and k != "tenure_years")}


# --- Filter, sort and total -------------------------------------------------

def _number(field: Optional[str], value: Any) -> Any:
    try:
        return float(value) if field in _NUMERIC_FIELDS and value is not None else value
    except (TypeError, ValueError):
        return value


_OPERATORS = {
    "eq": lambda a, b: a == b,
    "neq": lambda a, b: a != b,
    "gt": lambda a, b: a is not None and a > b,
    "gte": lambda a, b: a is not None and a >= b,
    "lt": lambda a, b: a is not None and a < b,
    "lte": lambda a, b: a is not None and a <= b,
    "contains": lambda a, b: a is not None and str(b).lower() in str(a).lower(),
    "in": lambda a, b: a in (b or []),
}


def apply_filters(rows: list[dict], filters: Optional[list[dict]]) -> list[dict]:
    for f in filters or []:
        field, matches = f.get("field"), _OPERATORS.get(f.get("operator", "eq"))
        if field and matches:
            wanted = _number(field, f.get("value"))
            rows = [r for r in rows if matches(_number(field, r.get(field)), wanted)]
    return rows


def apply_sort(rows: list[dict], sort: Optional[dict]) -> list[dict]:
    if not sort or not sort.get("field"):
        return rows
    field = sort["field"]
    return sorted(rows, key=lambda r: (r.get(field) is None, r.get(field)), reverse=sort.get("direction") == "desc")


_TOTALS = {"avg": lambda v: sum(v) / len(v), "sum": sum, "min": min, "max": max}


def apply_aggregate(rows: list[dict], group_by: Optional[str], aggregate: dict) -> Any:
    kind, field = aggregate.get("type", "count"), aggregate.get("field")

    def total(group: list[dict]) -> Any:
        if kind == "count":
            return len(group)
        values = [v for v in (_number(field, r.get(field)) for r in group) if v is not None]
        return _TOTALS[kind](values) if values and kind in _TOTALS else None

    if not group_by:
        return total(rows)
    groups: dict[Any, list[dict]] = {}
    for r in rows:
        groups.setdefault(r.get(group_by), []).append(r)
    return {str(name): total(group) for name, group in groups.items()}
