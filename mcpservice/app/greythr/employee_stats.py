"""Counts and averages over people: headcount, tenure, gender and departments."""
from __future__ import annotations

import statistics
from typing import Callable, Optional

from app.greythr.client import SyntheticHRClient
from app.greythr.employee_query import tenure_filters
from app.greythr.people import people_in_scope


async def count(
    client: SyntheticHRClient, *, manager_no: Optional[str] = None, department: Optional[str] = None,
    has_manager: Optional[bool] = None, min_tenure_years: Optional[float] = None,
    max_tenure_years: Optional[float] = None,
) -> dict:
    filters = tenure_filters(min_tenure_years, max_tenure_years)
    if has_manager is not None:
        filters.append({"field": "has_manager", "operator": "eq", "value": has_manager})
    rows = await people_in_scope(client, manager_no=manager_no, department=department, filters=filters)
    return {"count": len(rows), "last_synced_at": None}


def _tenure(rows: list[dict]) -> dict:
    years = [r["tenure_years"] for r in rows if r["tenure_years"] is not None]
    return {"headcount": len(rows), "average_years": sum(years) / len(years) if years else None,
            "median_years": statistics.median(years) if years else None}


def band(years: float) -> str:
    """Exactly 10 years counts as "10+", not "6-10"."""
    return "0-2" if years < 3 else "3-5" if years < 6 else "6-10" if years < 10 else "10+"


def _tenure_bands(rows: list[dict]) -> dict[str, int]:
    bands = {"0-2": 0, "3-5": 0, "6-10": 0, "10+": 0}
    for r in rows:
        if r["tenure_years"] is not None:
            bands[band(r["tenure_years"])] += 1
    return bands


def gender_of(value: Optional[str]) -> str:
    return {"m": "male", "f": "female"}.get((value or "").strip().lower()[:1], "unspecified")


def _genders(rows: list[dict]) -> dict[str, int]:
    counts = {"male": 0, "female": 0, "unspecified": 0}
    for r in rows:
        counts[gender_of(r["gender"])] += 1
    return counts


async def _per_department(client: SyntheticHRClient, figure: Callable[[list[dict]], object]) -> dict:
    groups: dict[str, list[dict]] = {}
    for r in await people_in_scope(client):
        if r["department"]:
            groups.setdefault(r["department"], []).append(r)
    return {name: figure(rows) for name, rows in groups.items()}


async def average_tenure(
    client: SyntheticHRClient, *, manager_no: Optional[str] = None, department: Optional[str] = None,
) -> dict:
    return {**_tenure(await people_in_scope(client, manager_no=manager_no, department=department)), "last_synced_at": None}


async def tenure_distribution(
    client: SyntheticHRClient, *, manager_no: Optional[str] = None, department: Optional[str] = None,
) -> dict:
    rows = await people_in_scope(client, manager_no=manager_no, department=department)
    return {"buckets": _tenure_bands(rows), "last_synced_at": None}


async def department_average_tenure(client: SyntheticHRClient) -> dict:
    return {"departments": await _per_department(client, _tenure), "last_synced_at": None}


async def department_tenure_distribution(client: SyntheticHRClient) -> dict:
    return {"departments": await _per_department(client, _tenure_bands), "last_synced_at": None}


async def department_gender_distribution(client: SyntheticHRClient) -> dict:
    return {"departments": await _per_department(client, _genders), "last_synced_at": None}


async def list_departments(client: SyntheticHRClient) -> dict:
    sizes = await _per_department(client, len)
    return {"departments": [{"name": n, "headcount": sizes[n]} for n in sorted(sizes)], "last_synced_at": None}
