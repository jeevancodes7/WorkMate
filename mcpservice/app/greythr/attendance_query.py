"""Live GreytHR-backed attendance query engine -- GET-only,"""
from __future__ import annotations

import calendar
from datetime import date as _date
from typing import Any, Optional

from app.greythr.client import SyntheticHRClient
from app.greythr.config import (
    ATTENDANCE_INSIGHTS_PATH,
    ATTENDANCE_MUSTER_ALL_PATH,
    ATTENDANCE_MUSTER_PATH,
    DEFAULT_PAGE_SIZE,
)
from app.greythr.people import fetch_roster
from app.greythr.identity import resolve_gid

SUCCESS = "SUCCESS"
NOT_FOUND = "NOT_FOUND"
NOT_AVAILABLE = "NOT_AVAILABLE"
NOT_AUTHORIZED = "NOT_AUTHORIZED"

_NOT_AVAILABLE_MESSAGE = (
    "This isn't available yet -- GreytHR doesn't expose this operation for "
    "this tenant/API key as currently configured (phase 1)."
)
_NOT_AUTHORIZED_MESSAGE = "I'm not able to perform that action in this phase -- read-only access only right now."


def _parse_hhmm(value: Optional[str]) -> Optional[float]:
    if not value:
        return None
    try:
        h, m = value.split(":")
        return int(h) + int(m) / 60
    except (ValueError, AttributeError):
        return None


def _is_future_date(iso_date: Optional[str]) -> bool:
    if not iso_date:
        return False
    try:
        y, m, d = int(iso_date[0:4]), int(iso_date[5:7]), int(iso_date[8:10])
        return _date(y, m, d) > _date.today()
    except (ValueError, IndexError):
        return False


def _derive_status(summary: dict) -> str:
    """The final fallback ("no check-in and no check-out recorded" -> "absent") previously fired identically
    whether the date was a genuine past absence OR a date that simply hasn't happened yet."""
    if summary.get("onLeave"):
        return "on_leave"
    if summary.get("holidayAbsent"):
        return "holiday"
    if summary.get("dayType") in ("RestDay", "OffDay"):
        return "weekend"
    if summary.get("absentReason"):
        return "absent"
    if summary.get("firstInTime") is None and summary.get("lastOutTime") is None:
        if _is_future_date(summary.get("attendanceDate")):
            return "upcoming"
        return "absent"
    return "present"


def _to_record(entry: dict) -> dict:
    summary = entry.get("summary") or {}
    return {
        "date": summary.get("attendanceDate"),
        "status": _derive_status(summary),
        "check_in": summary.get("firstInTime"),
        "check_out": summary.get("lastOutTime"),
        "work_hours": _parse_hhmm(summary.get("actualWorkHrs")),
    }


async def _fetch_muster(
    client: SyntheticHRClient, employee_no: str, start_date: str, end_date: str,
) -> tuple[Optional[list[dict]], Optional[str]]:
    gid = await resolve_gid(client, employee_no)
    if gid is None:
        return None, "no employee found with that employee number"
    raw = await client.get(
        ATTENDANCE_MUSTER_PATH.format(employee_id=gid), params={"start": start_date, "end": end_date},
    )
    return raw.get("records", []), None


async def get_daily(client: SyntheticHRClient, employee_no: str, date: str) -> dict[str, Any]:
    records, error = await _fetch_muster(client, employee_no, date, date)
    if error:
        return {"category": NOT_FOUND, "record": None, "error": error}
    if not records:
        return {"category": NOT_FOUND, "record": None, "error": "no attendance record for that date"}
    return {"category": SUCCESS, "record": _to_record(records[0])}


async def get_status(client: SyntheticHRClient, employee_no: str, date: str) -> dict[str, Any]:
    result = await get_daily(client, employee_no, date)
    if result["category"] != SUCCESS:
        return {"category": result["category"], "date": date, "status": None, "error": result.get("error")}
    return {"category": SUCCESS, "date": date, "status": result["record"]["status"]}


async def get_swipe_details(client: SyntheticHRClient, employee_no: str, date: str) -> dict[str, Any]:
    result = await get_daily(client, employee_no, date)
    if result["category"] != SUCCESS:
        return {"category": result["category"], "date": date, "check_in": None, "check_out": None, "error": result.get("error")}
    r = result["record"]
    return {"category": SUCCESS, "date": date, "check_in": r["check_in"], "check_out": r["check_out"]}


async def get_history(client: SyntheticHRClient, employee_no: str, start_date: str, end_date: str) -> dict[str, Any]:
    records, error = await _fetch_muster(client, employee_no, start_date, end_date)
    if error:
        return {"category": NOT_FOUND, "records": [], "error": error}
    return {"category": SUCCESS, "records": [_to_record(e) for e in records]}


async def get_working_hours(client: SyntheticHRClient, employee_no: str, start_date: str, end_date: str) -> dict[str, Any]:
    records, error = await _fetch_muster(client, employee_no, start_date, end_date)
    if error:
        return {"category": NOT_FOUND, "daily": [], "total_working_hours": 0.0, "error": error}
    daily = [{"date": r["date"], "working_hours": r["work_hours"] or 0.0} for r in (_to_record(e) for e in records)]
    total = sum(d["working_hours"] for d in daily)
    return {"category": SUCCESS, "daily": daily, "total_working_hours": total}


async def get_monthly(client: SyntheticHRClient, employee_no: str, month: str) -> dict[str, Any]:
    """`month` is "YYYY-MM"."""
    year, mon = int(month[:4]), int(month[5:7])
    start_date = f"{month}-01"
    end_date = f"{month}-{calendar.monthrange(year, mon)[1]:02d}"
    records, error = await _fetch_muster(client, employee_no, start_date, end_date)
    if error:
        return {"category": NOT_FOUND, "summary": {}, "records": [], "error": error}
    mapped = [_to_record(e) for e in records]
    summary = {
        "present_days": sum(1 for r in mapped if r["status"] == "present"),
        "absent_days": sum(1 for r in mapped if r["status"] == "absent"),
        # A month spanning today (or a future month) genuinely contains days that haven't happened yet --
        # counted here explicitly.
        "upcoming_days": sum(1 for r in mapped if r["status"] == "upcoming"),
        "missing_punches": sum(
            1 for r in mapped if r["status"] == "present" and (r["check_in"] is None or r["check_out"] is None)
        ),
    }
    return {"category": SUCCESS, "summary": summary, "records": mapped}


# Confirmed live 2026-10-01 against the real tenant -- the ONLY confirmed values for `status`.
_INSIGHTS_STATUS_LABELS = {"P": "present", "H": "holiday", "L": "leave", "O": "off", "A": "absent"}


async def get_insights_summary(client: SyntheticHRClient, employee_no: str, start_date: str, end_date: str) -> dict[str, Any]:
    """Attendance summary/insights over an arbitrary date range (including a full year) -- CONFIRMED LIVE
    2026-10-01, backs get_attendance_summary."""
    gid = await resolve_gid(client, employee_no)
    if gid is None:
        return {"category": NOT_FOUND, "error": "no employee found with that employee number"}

    raw = await client.get(ATTENDANCE_INSIGHTS_PATH.format(employee_id=gid), params={"start": start_date, "end": end_date})
    if not isinstance(raw, dict):
        return {"category": NOT_FOUND, "error": "attendance summary response was empty or malformed"}

    status_entries = [
        {"code": entry.get("type"), "label": _INSIGHTS_STATUS_LABELS.get(entry.get("type")), "days": entry.get("days")}
        for entry in (raw.get("status") or [])
    ]
    days = {entry["type"]: entry.get("days") for entry in (raw.get("days") or []) if entry.get("type")}
    averages = {entry["type"]: entry.get("average") for entry in (raw.get("averages") or []) if entry.get("type")}

    return {
        "category": SUCCESS,
        "start_date": raw.get("startDate", start_date),
        "end_date": raw.get("endDate", end_date),
        "status": status_entries,
        "days": days,
        "averages": averages,
    }


async def get_exceptions(client: SyntheticHRClient, employee_no: str, start_date: str, end_date: str) -> dict[str, Any]:
    records, error = await _fetch_muster(client, employee_no, start_date, end_date)
    if error:
        return {"category": NOT_FOUND, "exceptions": [], "error": error}
    exceptions = [
        {"date": (e.get("summary") or {}).get("attendanceDate"), "details": e["exceptions"]}
        for e in records if e.get("exceptions")
    ]
    return {"category": SUCCESS, "exceptions": exceptions}


async def get_shift_details(client: SyntheticHRClient, employee_no: str, date: str) -> dict[str, Any]:
    records, error = await _fetch_muster(client, employee_no, date, date)
    if error:
        return {"category": NOT_FOUND, "date": date, "shift": None, "error": error}
    if not records:
        return {"category": NOT_FOUND, "date": date, "shift": None, "error": "no attendance record for that date"}
    shift = (records[0].get("summary") or {}).get("shift") or {}
    return {
        "category": SUCCESS, "date": date,
        "shift": {"shift_name": shift.get("name"), "start_time": shift.get("startTime"), "end_time": shift.get("endTime")},
    }


async def _fetch_muster_all(client: SyntheticHRClient, start_date: str, end_date: str) -> list[dict]:
    """The "All employees - Attendance Muster" GreytHR GET endpoint."""
    return await client.get_paginated(
        ATTENDANCE_MUSTER_ALL_PATH, params={"start": start_date, "end": end_date}, page_size=DEFAULT_PAGE_SIZE,
    )


async def get_bulk_attendance_summary(
    client: SyntheticHRClient, employee_nos: list[str], date: str,
) -> dict[str, Any]:
    """Aggregated single-day attendance across a GIVEN list of employee_nos."""
    if not employee_nos:
        return {"category": SUCCESS, "date": date, "summary": {}, "entries": []}

    needles = {no.strip().upper() for no in employee_nos}
    rows = await fetch_roster(client)
    gid_to_needle = {
        r["_gid"]: r["employee_id"].strip().upper()
        for r in rows
        if r.get("_gid") is not None and r["employee_id"].strip().upper() in needles
    }

    groups = await _fetch_muster_all(client, date, date)
    record_by_needle: dict[str, dict] = {}
    for group in groups:
        needle = gid_to_needle.get(group.get("employeeId"))
        if needle is None:
            continue
        day_records = group.get("records") or []
        if day_records:
            record_by_needle[needle] = _to_record(day_records[0])

    counts = {"present": 0, "absent": 0, "on_leave": 0, "holiday": 0, "weekend": 0, "upcoming": 0, "unknown": 0}
    entries = []
    for original in employee_nos:
        needle = original.strip().upper()
        record = record_by_needle.get(needle)
        if record is not None:
            counts[record["status"]] = counts.get(record["status"], 0) + 1
            entries.append({"employee_no": original, "status": record["status"], "error": None})
        else:
            counts["unknown"] += 1
            entries.append({"employee_no": original, "status": None, "error": "no attendance record for that date"})

    return {"category": SUCCESS, "date": date, "summary": counts, "entries": entries}


def _calendar_day_count(start_date: str, end_date: str) -> int:
    try:
        start, end = _date.fromisoformat(start_date), _date.fromisoformat(end_date)
    except ValueError:
        return 0
    return max((end - start).days + 1, 0)


def _extract_shift(summary: dict) -> Optional[dict]:
    """Safe, non-assuming extraction of records[].summary.shift -- confirmed live for the SINGLE-employee muster
    response (backs get_shift_details)."""
    shift = summary.get("shift")
    if not isinstance(shift, dict):
        return None
    name = shift.get("name")
    if name is None:
        return None
    return {"shift_name": name, "shift_code": shift.get("code"), "start_time": shift.get("startTime"), "end_time": shift.get("endTime")}


_UNSUPPORTED_METRICS_NOTE = (
    "late-in, early-out, exception, and penalty counts, and an attendance percentage, are not included -- "
    "the bulk attendance endpoint does not provide these in a reliable, policy-equivalent, or fully-covered "
    "form; do not estimate or derive them from check-in times or free-text exception descriptions."
)


async def get_team_attendance_summary(
    client: SyntheticHRClient, employee_nos: list[str], start_date: str, end_date: str,
) -> dict[str, Any]:
    """Aggregated attendance summary across a GIVEN list of employee_nos (already resolved/authorized by the
    caller, same trust convention as get_bulk_attendance_summary above) over an arbitrary date range."""
    expected_days = _calendar_day_count(start_date, end_date)
    if not employee_nos:
        return {
            "category": SUCCESS, "start_date": start_date, "end_date": end_date,
            "authorized_team_size": 0, "employees_with_records": 0, "employees_missing_records": [],
            "status_totals": {}, "average_working_hours": None, "average_working_hours_basis_days": 0,
            "shift_counts": [], "days_without_shift_data": 0, "employees": [],
            "note": _UNSUPPORTED_METRICS_NOTE,
        }

    needles = {no.strip().upper() for no in employee_nos}
    rows = await fetch_roster(client)
    gid_to_needle = {
        r["_gid"]: r["employee_id"].strip().upper()
        for r in rows
        if r.get("_gid") is not None and r["employee_id"].strip().upper() in needles
    }

    groups = await _fetch_muster_all(client, start_date, end_date)
    records_by_needle: dict[str, dict[str, dict]] = {}
    for group in groups:
        needle = gid_to_needle.get(group.get("employeeId"))
        if needle is None:
            continue
        bucket = records_by_needle.setdefault(needle, {})
        for entry in (group.get("records") or []):
            attendance_date = (entry.get("summary") or {}).get("attendanceDate")
            if attendance_date is None:
                continue
            bucket.setdefault(attendance_date, entry)  # first-seen wins on a duplicate day

    team_status_totals: dict[str, int] = {}
    team_hours: list[float] = []
    shift_counts: dict[str, dict] = {}
    days_without_shift_data = 0
    employees_out: list[dict] = []
    employees_with_records = 0
    employees_missing_records: list[str] = []

    for original in employee_nos:
        needle = original.strip().upper()
        day_entries = records_by_needle.get(needle) or {}
        if not day_entries:
            employees_missing_records.append(original)
            employees_out.append({
                "employee_no": original, "records_found": 0, "expected_days": expected_days,
                "status_counts": {}, "average_working_hours": None, "shifts": [],
            })
            continue

        employees_with_records += 1
        emp_status_counts: dict[str, int] = {}
        emp_hours: list[float] = []
        emp_shift_names: set[str] = set()

        for entry in day_entries.values():
            record = _to_record(entry)
            emp_status_counts[record["status"]] = emp_status_counts.get(record["status"], 0) + 1
            team_status_totals[record["status"]] = team_status_totals.get(record["status"], 0) + 1
            if record["work_hours"] is not None:
                emp_hours.append(record["work_hours"])
                team_hours.append(record["work_hours"])

            shift = _extract_shift(entry.get("summary") or {})
            if shift is None:
                days_without_shift_data += 1
            else:
                emp_shift_names.add(shift["shift_name"])
                key = f'{shift["shift_name"]}|{shift.get("shift_code")}'
                bucket = shift_counts.setdefault(
                    key, {"shift_name": shift["shift_name"], "shift_code": shift.get("shift_code"), "days": 0},
                )
                bucket["days"] += 1

        employees_out.append({
            "employee_no": original, "records_found": len(day_entries), "expected_days": expected_days,
            "status_counts": emp_status_counts,
            "average_working_hours": (sum(emp_hours) / len(emp_hours)) if emp_hours else None,
            "shifts": sorted(emp_shift_names),
        })

    return {
        "category": SUCCESS, "start_date": start_date, "end_date": end_date,
        "authorized_team_size": len(employee_nos),
        "employees_with_records": employees_with_records,
        "employees_missing_records": employees_missing_records,
        "status_totals": team_status_totals,
        "average_working_hours": (sum(team_hours) / len(team_hours)) if team_hours else None,
        "average_working_hours_basis_days": len(team_hours),
        "shift_counts": list(shift_counts.values()),
        "days_without_shift_data": days_without_shift_data,
        "employees": employees_out,
        "note": _UNSUPPORTED_METRICS_NOTE,
    }


async def not_available(**_kwargs: Any) -> dict[str, Any]:
    return {"category": NOT_AVAILABLE, "error": _NOT_AVAILABLE_MESSAGE}


async def not_authorized(**_kwargs: Any) -> dict[str, Any]:
    return {"category": NOT_AUTHORIZED, "error": _NOT_AUTHORIZED_MESSAGE}
