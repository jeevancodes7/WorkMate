"""Live GreytHR-backed leave query engine -- GET-only, phase 1."""
from __future__ import annotations

import logging
from datetime import date
from typing import Any, Optional

from app.greythr.client import SyntheticHRClient
from app.greythr.config import (
    DEFAULT_PAGE_SIZE,
    LEAVE_BALANCE_PATH,
    LEAVE_TRANSACTIONS_ALL_PATH,
    LEAVE_TRANSACTIONS_PATH,
)
from app.greythr.people import fetch_roster
from app.greythr.identity import resolve_gid
from app.greythr.synthetic import LEAVE_TYPE_LABELS

logger = logging.getLogger("mcpservice.greythr.leave_query")

SUCCESS = "SUCCESS"
NOT_FOUND = "NOT_FOUND"
NOT_AVAILABLE = "NOT_AVAILABLE"

_NOT_AVAILABLE_MESSAGE = (
    "This isn't available yet -- GreytHR doesn't expose this operation for "
    "this tenant/API key as currently configured (phase 1)."
)


def _consumed_days(entry: dict, employee_no: str) -> float:
    """`_transaction_record` below already guards its sibling `days` field with `abs(entry.get("days") or 0)`
    because GreytHR can return negative raw values there (confirmed by that field's own test fixtures)."""
    raw_consumed = entry.get("availed") or 0
    if raw_consumed < 0:
        logger.warning(
            "GreytHR returned a negative 'availed' value",
            extra={"employee_no": employee_no, "raw_value": raw_consumed},
        )
    return abs(raw_consumed)


async def get_balance(client: SyntheticHRClient, employee_no: str, year: int) -> dict[str, Any]:
    gid = await resolve_gid(client, employee_no)
    if gid is None:
        return {"category": NOT_FOUND, "balances": [], "error": "no employee found with that employee number"}
    raw = await client.get(LEAVE_BALANCE_PATH.format(employee_id=gid, year=year))
    balances = [
        {
            "leave_type": entry.get("leaveTypeCategory"),
            "year": year,
            "granted": entry.get("grant"),
            "consumed": _consumed_days(entry, employee_no),
            "available": entry.get("balance"),
            # GreytHR's own pending-days bucket -- confirmed live 2026-09-18
            # (present on every entry, e.g. 0 for an employee with nothing
            # currently pending), previously fetched and silently discarded.
            "pending": entry.get("applied"),
        }
        for entry in raw.get("list", [])
    ]
    return {"category": SUCCESS, "balances": balances}


async def get_leave_types(client: SyntheticHRClient, employee_no: str, year: int) -> dict[str, Any]:
    """get_leave_types used to be an unconditional not_available() stub -- no separate "leave type catalog"
    GreytHR endpoint was ever found (confirmed again this session: no such path exists in config.py)."""
    balance_result = await get_balance(client, employee_no, year)
    if balance_result["category"] != SUCCESS:
        return {"category": balance_result["category"], "leave_types": [], "error": balance_result.get("error")}
    leave_types = [{"leave_type": b["leave_type"]} for b in balance_result["balances"] if b.get("leave_type")]
    return {"category": SUCCESS, "leave_types": leave_types}


def _transaction_record(entry: dict) -> dict:
    """`leaveTypeCategory` is a labeled dict for one employee but a bare
    numeric code on the "All employees" path. Known codes are translated to
    their label; an unknown one is passed through rather than guessed."""
    category = entry.get("leaveTypeCategory")
    leave_type = category.get("description") if isinstance(category, dict) else LEAVE_TYPE_LABELS.get(category, category)
    return {
        "leave_type": leave_type,
        "start_date": entry.get("fromDate"),
        "end_date": entry.get("toDate"),
        "status": _transaction_status(entry),
        "days": abs(entry.get("days") or 0),
        "reason": entry.get("reason"),
    }


def _transaction_status(entry: dict) -> str:
    """Every transaction carries its own `leaveTransactionType` dict."""
    if entry.get("cancelled"):
        return "cancelled"
    txn_type = (entry.get("leaveTransactionType") or {}).get("description", "")
    if txn_type.strip().lower() == "availed":
        return "availed"
    return "pending"


async def get_history(
    client: SyntheticHRClient, employee_no: str,
    start_date: Optional[str] = None, end_date: Optional[str] = None,
) -> dict[str, Any]:
    """`start_date`/`end_date` are optional additions."""
    gid = await resolve_gid(client, employee_no)
    if gid is None:
        return {"category": NOT_FOUND, "history": [], "error": "no employee found with that employee number"}
    today = date.today()
    params = {
        "start": start_date or date(today.year, 1, 1).isoformat(),
        "end": end_date or today.isoformat(),
    }
    raw = await client.get(LEAVE_TRANSACTIONS_PATH.format(employee_id=gid), params=params)
    history = [_transaction_record(entry) for entry in raw.get("list", [])]
    return {"category": SUCCESS, "history": history}


async def get_bulk_leave_calendar(
    client: SyntheticHRClient, employee_nos: list[str], start_date: str, end_date: str,
) -> dict[str, Any]:
    """Leave transactions across a GIVEN list of employee_nos."""
    if not employee_nos:
        return {"category": SUCCESS, "entries": []}

    needles = {no.strip().upper() for no in employee_nos}
    rows = await fetch_roster(client)
    gid_to_needle = {
        r["_gid"]: r["employee_id"].strip().upper()
        for r in rows
        if r.get("_gid") is not None and r["employee_id"].strip().upper() in needles
    }

    groups = await client.get_paginated(
        LEAVE_TRANSACTIONS_ALL_PATH, params={"start": start_date, "end": end_date}, page_size=DEFAULT_PAGE_SIZE,
    )
    records_by_needle: dict[str, list[dict]] = {}
    for group in groups:
        needle = gid_to_needle.get(group.get("employeeId"))
        if needle is None:
            continue
        records_by_needle.setdefault(needle, []).extend(
            _transaction_record(entry) for entry in (group.get("list") or [])
        )

    entries = [
        {"employee_no": original, "leave_records": records_by_needle.get(original.strip().upper(), [])}
        for original in employee_nos
    ]
    return {"category": SUCCESS, "entries": entries}


async def not_available(**_kwargs: Any) -> dict[str, Any]:
    return {"category": NOT_AVAILABLE, "error": _NOT_AVAILABLE_MESSAGE}
