"""Answers about people: profile, search, directory and who reports to whom."""
from __future__ import annotations

import difflib
import logging
from typing import Any, Optional

from app.greythr.client import GreytHRError, SyntheticHRClient
from app.greythr.config import EMPLOYEE_FAMILY_PATH, EMPLOYEE_PF_PATH, EMPLOYEE_VISA_PATH
from app.greythr.people import (
    apply_aggregate, apply_filters, apply_sort, find, load_people, people_in_scope, same_id, shown,
)

logger = logging.getLogger("mcpservice.greythr.employee_query")

_MAX_ROWS = 50


def tenure_filters(min_tenure_years: Optional[float], max_tenure_years: Optional[float]) -> list[dict]:
    bounds = (("gte", min_tenure_years), ("lte", max_tenure_years))
    return [{"field": "tenure_years", "operator": o, "value": v} for o, v in bounds if v is not None]


async def run_query(
    client: SyntheticHRClient, *, manager_no: Optional[str] = None, department: Optional[str] = None,
    filters: Optional[list[dict]] = None, group_by: Optional[str] = None, aggregate: Optional[dict] = None,
    sort: Optional[dict] = None, limit: Optional[int] = None,
) -> dict:
    """`manager_no` and `department` are the already authorized boundary, never what the LLM asked for."""
    rows = await people_in_scope(client, manager_no=manager_no, department=department, filters=filters)
    if aggregate:
        return {"aggregate": apply_aggregate(rows, group_by, aggregate), "last_synced_at": None}
    mentioned = {f.get("field") for f in filters or []} | {group_by, (sort or {}).get("field")}
    top = apply_sort(rows, sort)[:min(limit or _MAX_ROWS, _MAX_ROWS)]
    return {
        "results": [shown(r, mentioned, details=department is not None, managers=manager_no is not None)
                    for r in top],
        "total_matched": len(rows), "truncated": len(rows) > len(top), "last_synced_at": None,
    }


async def get_directory(
    client: SyntheticHRClient, *, manager_no: Optional[str] = None, department: Optional[str] = None,
    min_tenure_years: Optional[float] = None, max_tenure_years: Optional[float] = None,
) -> dict:
    """The full list, never cut short."""
    rows = await people_in_scope(client, manager_no=manager_no, department=department,
                                 filters=tenure_filters(min_tenure_years, max_tenure_years))
    return {"entries": [shown(r, details=True, managers=manager_no is not None) for r in rows], "total_count": len(rows),
            "last_synced_at": None}


# --- Search -----------------------------------------------------------------

_CLOSE_ENOUGH = 0.82  # a small typo scores above this, a different name does not
_SAME_SCORE = 0.05  # names this close to the best match are all returned, so the user can choose


def _plain_name(name: Optional[str]) -> str:
    return " ".join((name or "").lower().split())


def _similar_names(name: str, rows: list[dict]) -> list[dict]:
    scored = [(difflib.SequenceMatcher(None, _plain_name(name), _plain_name(r["name"])).ratio(), r)
              for r in rows if r.get("name")]
    best = max((score for score, _ in scored), default=0)
    return [r for score, r in scored if best >= _CLOSE_ENOUGH and score >= max(_CLOSE_ENOUGH, best - _SAME_SCORE)]


def _by_name(name: str, rows: list[dict]) -> list[dict]:
    """The exact name, else names containing it, else small typos."""
    return ([r for r in rows if _plain_name(r["name"]) == _plain_name(name)]
            or apply_filters(rows, [{"field": "name", "operator": "contains", "value": name}])
            or _similar_names(name, rows))


async def search(
    client: SyntheticHRClient, *, name: Optional[str] = None, employee_no: Optional[str] = None,
    department: Optional[str] = None, designation: Optional[str] = None, work_location: Optional[str] = None,
    reporting_manager: Optional[str] = None, cost_center: Optional[str] = None,
) -> dict:
    mentioned: set[str] = set()
    if employee_no:  # an exact number finds that person, whatever else was given and even if they have left
        person = find(await load_people(client), employee_no)
        rows = [person] if person else []
    else:
        wanted = {"department": department, "designation": designation, "office_location": work_location,
                  "cost_centre": cost_center}
        filters = [{"field": f, "operator": "contains", "value": v} for f, v in wanted.items() if v]
        if reporting_manager:
            filters.append({"field": "reporting_manager_id", "operator": "eq", "value": same_id(reporting_manager)})
        mentioned = {f["field"] for f in filters}
        rows = await people_in_scope(client, filters=filters)
    if name:
        rows = _by_name(name, rows)
    return {"results": [shown(r, mentioned, details=not employee_no) for r in rows[:_MAX_ROWS]], "last_synced_at": None}


# --- One person -------------------------------------------------------------

async def _own_record(client: SyntheticHRClient, path: str, gid: int, default: Any) -> Any:
    """PF, visa and family: missing data must not fail the whole profile."""
    try:
        return await client.get(path.format(employee_id=gid))
    except GreytHRError:
        logger.warning("no data at %s for employeeId=%s", path, gid)
        return default


async def get_profile(client: SyntheticHRClient, employee_no: str) -> dict:
    row = find(await load_people(client), employee_no)
    if row is None:
        return {"profile": None, "last_synced_at": None}
    profile = {k: v for k, v in row.items() if not k.startswith("_") and k not in ("tenure_years", "has_manager")}
    profile["manager_email"] = row["_managers"][0]["official_email"] if row["_managers"] else None
    # agentservice shows these three only to the person themselves.
    profile["pf_esi"] = await _own_record(client, EMPLOYEE_PF_PATH, row["_gid"], None)
    profile["visa_details"] = await _own_record(client, EMPLOYEE_VISA_PATH, row["_gid"], [])
    profile["family_members"] = await _own_record(client, EMPLOYEE_FAMILY_PATH, row["_gid"], [])
    return {"profile": profile, "last_synced_at": None}


# --- Who reports to whom ----------------------------------------------------

def _scope_facts(row: Optional[dict], employee_no: str) -> dict:
    """What an access check needs. Someone unknown has no managers, so nobody gets access through them."""
    return {
        "target_employee_no": row["employee_id"] if row else employee_no,
        "target_department": row["department"] if row else None,
        "target_cost_centre": row.get("cost_centre") if row else None,
        "manager_chain": [m["employee_id"] for m in row["_managers"]] if row else [],
    }


async def get_bulk_hierarchy_context(client: SyntheticHRClient, employee_nos: list[str]) -> dict:
    rows = await load_people(client)
    return {"results": {same_id(no): _scope_facts(find(rows, no), no) for no in employee_nos}, "last_synced_at": None}


def _person(row: dict) -> dict:
    return {"employee_id": row["employee_id"], "name": row["name"], "designation": row["designation"] or "",
            "manager_id": row["reporting_manager_id"]}


def direct_reports(rows: list[dict], employee_no: str) -> list[dict]:
    return [r for r in rows if r["employment_status"] == "active"
            and same_id(r["reporting_manager_id"]) == same_id(employee_no)]


async def get_hierarchy(client: SyntheticHRClient, employee_no: str) -> dict:
    rows = await load_people(client)
    row = find(rows, employee_no)
    return {
        **_scope_facts(row, employee_no),
        "manager_chain_entries": [_person(m) for m in row["_managers"]] if row else [],
        "direct_reports": [_person(r) for r in direct_reports(rows, employee_no)] if row else [],
        "last_synced_at": None,
    }


async def get_management_status(client: SyntheticHRClient, employee_nos: list[str]) -> dict:
    """Whether each person has anyone reporting to them, and how many."""
    rows = await load_people(client)
    counts = {no: len(direct_reports(rows, no)) for no in employee_nos}
    return {"results": {no: {"is_manager": n > 0, "direct_report_count": n} for no, n in counts.items()},
            "last_synced_at": None}


async def list_managers(client: SyntheticHRClient) -> dict:
    rows = await load_people(client)
    managers = [{"employee_id": r["employee_id"], "name": r["name"],
                 "direct_report_count": len(direct_reports(rows, r["employee_id"]))}
                for r in rows if r["employment_status"] == "active"]
    managers = sorted((m for m in managers if m["direct_report_count"]), key=lambda m: m["name"] or "")
    return {"managers": managers, "last_synced_at": None}
