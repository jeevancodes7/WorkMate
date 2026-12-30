"""Answers greytHR API paths from the local synthetic database."""
from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import threading
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Any, Callable, Optional

from app.greythr import config, synthetic
from libs.resilience.single_flight import SingleFlight


class GreytHRError(Exception):
    """The HR data could not be read."""


class GreytHRNotFoundError(GreytHRError):
    """No such employee or path (greytHR's 404)."""


_update_lock = threading.Lock()


class SyntheticHRClient:
    def __init__(self, path: Optional[Path] = None) -> None:
        self._path = path or synthetic.db_path()
        self._current_on: Optional[date] = None
        self.single_flight = SingleFlight()

    async def get(self, path: str, params: Optional[dict] = None) -> Any:
        """One response, exactly as greytHR shapes it (list paths are paged)."""
        params = params or {}
        body, is_list = await asyncio.to_thread(self._read, path, params)
        if not is_list:
            return body
        page, size = int(params.get("page", 0)), int(params.get("size", config.DEFAULT_PAGE_SIZE))
        return {"data": body[page * size:(page + 1) * size],
                "pages": {"hasNext": (page + 1) * size < len(body), "totalElements": len(body)}}

    async def get_paginated(self, path: str, params: Optional[dict] = None, page_size: int = 200) -> list[dict]:
        """Every row of a list path. It is one local read, so there are no pages to follow."""
        body, _ = await asyncio.to_thread(self._read, path, params or {})
        return body

    async def run(self, query: Callable[[sqlite3.Connection], Any]) -> Any:
        """Runs a read-only query function against the database (see analytics.py)."""
        def _run() -> Any:
            try:
                self._ensure_current()
                with closing(synthetic.connect(self._path)) as db:
                    return query(db)
            except sqlite3.Error as exc:
                raise GreytHRError(f"could not read the HR database: {exc}") from exc
        return await asyncio.to_thread(_run)

    def _read(self, path: str, params: dict) -> tuple[Any, bool]:
        try:
            self._ensure_current()
            for pattern, handler, is_list in _ROUTES:
                match = pattern.fullmatch(path)
                if match:
                    with closing(synthetic.connect(self._path)) as db:
                        ids = {k: int(v) for k, v in match.groupdict().items()}
                        if "employee_id" in ids:
                            _require_employee(db, ids["employee_id"])
                        return handler(db, params, **ids), is_list
        except sqlite3.Error as exc:
            raise GreytHRError(f"could not read the HR database: {exc}") from exc
        raise GreytHRNotFoundError(f"not found: {path}")

    def _ensure_current(self) -> None:
        """Creates the database on first use and adds new days after midnight."""
        if self._current_on == date.today():
            return
        with _update_lock:
            synthetic.ensure(self._path)
            self._current_on = date.today()


# --- Employees --------------------------------------------------------------

def _require_employee(db: sqlite3.Connection, employee_id: int) -> None:
    if not db.execute("SELECT 1 FROM employees WHERE employeeId = ?", (employee_id,)).fetchone():
        raise GreytHRNotFoundError(f"no employee with id {employee_id}")


def _employee(row: sqlite3.Row) -> dict:
    service = round((date.today() - date.fromisoformat(row["dateOfJoin"])).days / 365.25, 1)
    return {
        "employeeId": row["employeeId"], "employeeNo": row["employeeNo"], "name": row["name"],
        "designation": row["designation"], "email": row["email"], "dateOfJoin": row["dateOfJoin"],
        "gender": row["gender"], "dateOfBirth": row["dateOfBirth"], "leftorg": bool(row["leftorg"]),
        "yearsInJob": service, "yearsInService": service, "relevantExperience": round(service + row["prevExperience"], 1),
        "prevExperience": row["prevExperience"], "probationPeriod": row["probationPeriod"],
    }


def _employees(db, params) -> list[dict]:
    return [_employee(r) for r in db.execute("SELECT * FROM employees ORDER BY employeeId")]


def _lookup(db, params) -> dict:
    row = db.execute("SELECT * FROM employees WHERE employeeNo = ?", (params.get("q", ""),)).fetchone()
    if row is None:
        raise GreytHRNotFoundError("no employee with that number")
    return _employee(row)


def _categories(db, params, employee_id: int) -> list[dict]:
    return [dict(r) for r in db.execute(
        "SELECT category, value, categoryDesc, valueDesc FROM employee_categories "
        "JOIN category_values USING (category, value) WHERE employeeId = ? ORDER BY category", (employee_id,))]


def _all_categories(db, params) -> list[dict]:
    grouped: dict[int, list[dict]] = {}
    for r in db.execute("SELECT * FROM employee_categories JOIN category_values USING (category, value) "
                        "ORDER BY employeeId, category"):
        grouped.setdefault(r["employeeId"], []).append(
            {k: r[k] for k in ("category", "value", "categoryDesc", "valueDesc")})
    return [{"employeeId": gid, "categoryList": entries} for gid, entries in grouped.items()]


def _manager_chains(db) -> dict[int, list[int]]:
    """employeeId -> [direct manager, their manager, ... top]."""
    manager_of = dict(db.execute("SELECT employeeId, managerId FROM employees").fetchall())
    chains = {}
    for gid in manager_of:
        chain, current = [], manager_of[gid]
        while current is not None and current not in chain:
            chain.append(current)
            current = manager_of.get(current)
        chains[gid] = chain
    return chains


def _org_tree(db, params, employee_id: int) -> list[dict]:
    """level 0 is the direct manager, -1 their manager, and so on up."""
    people = {r["employeeId"]: r for r in db.execute("SELECT employeeId, employeeNo, name FROM employees")}
    return [{"manager": dict(people[gid]), "level": -i} for i, gid in enumerate(_manager_chains(db)[employee_id])]


def _all_org_trees(db, params) -> list[dict]:
    return [{"employeeId": gid, "orgtree": chain or None} for gid, chain in _manager_chains(db).items()]


def _pf(db, params, employee_id: int) -> dict:
    row = db.execute("SELECT * FROM pf WHERE employeeId = ?", (employee_id,)).fetchone()
    if row is None:
        raise GreytHRNotFoundError("no PF record")
    return {"id": employee_id, "pfEligible": bool(row["pfEligible"]), "uan": row["uan"]}


def _visas(db, params, employee_id: int) -> list[dict]:
    return [dict(r) for r in db.execute("SELECT visaNo, country FROM visas WHERE employeeId = ?", (employee_id,))]


def _families(db, params, employee_id: int) -> list[dict]:
    return [dict(r) for r in db.execute("SELECT id, name, relationId FROM families WHERE employeeId = ?", (employee_id,))]


# --- Leave ------------------------------------------------------------------

# Used days are summed from the transactions, so balances always match history.
_BALANCE_SQL = """
SELECT g.*, COALESCE(SUM(CASE WHEN t.leaveTransactionType = 'Availed' THEN -t.days END), 0) AS availed,
       COALESCE(SUM(CASE WHEN t.leaveTransactionType = 'Applied' THEN -t.days END), 0) AS applied
FROM leave_grants g LEFT JOIN leave_transactions t
  ON t.employeeId = g.employeeId AND t.leaveTypeCategory = g.leaveTypeCategory AND t.cancelled = 0
 AND t.fromDate BETWEEN g.year || '-01-01' AND g.year || '-12-31'
WHERE g.year = ? AND (? IS NULL OR g.employeeId = ?)
GROUP BY g.employeeId, g.leaveTypeCategory ORDER BY g.employeeId, g.leaveTypeCategory"""


def _balance_entry(r: sqlite3.Row) -> dict:
    used = r["availed"] + r["lapsed"] + r["deducted"] + r["encashed"]
    return {
        "leaveTypeCategory": synthetic.LEAVE_TYPE_LABELS[r["leaveTypeCategory"]],
        "balance": r["openingBalance"] + r["grant"] - used, "openingBalance": r["openingBalance"],
        "grant": r["grant"], "availed": r["availed"], "applied": r["applied"], "lapsed": r["lapsed"],
        "deducted": r["deducted"], "encashed": r["encashed"],
    }


def _balance(db, params, employee_id: int, year: int) -> dict:
    return {"list": [_balance_entry(r) for r in db.execute(_BALANCE_SQL, (year, employee_id, employee_id))]}


def _all_balances(db, params, year: int) -> list[dict]:
    grouped: dict[int, list[dict]] = {}
    for r in db.execute(_BALANCE_SQL, (year, None, None)):
        grouped.setdefault(r["employeeId"], []).append(_balance_entry(r))
    return [{"employeeId": gid, "list": entries} for gid, entries in grouped.items()]


def _transaction_rows(db, params, employee_id: Optional[int] = None):
    return db.execute(
        "SELECT * FROM leave_transactions WHERE toDate >= ? AND fromDate <= ? AND (? IS NULL OR employeeId = ?) "
        "ORDER BY employeeId, fromDate", (params["start"], params["end"], employee_id, employee_id))


def _transaction(r: sqlite3.Row, category: Any) -> dict:
    kind = r["leaveTransactionType"]
    return {
        "leaveTypeCategory": category, "fromDate": r["fromDate"], "toDate": r["toDate"], "days": r["days"],
        "reason": r["reason"], "cancelled": bool(r["cancelled"]),
        "leaveTransactionType": {"id": 3 if kind == "Availed" else 1, "description": kind},
    }


def _transactions(db, params, employee_id: int) -> dict:
    return {"list": [_transaction(r, {"description": synthetic.LEAVE_TYPE_LABELS[r["leaveTypeCategory"]]})
                     for r in _transaction_rows(db, params, employee_id)]}


def _all_transactions(db, params) -> list[dict]:
    """greytHR sends only the numeric leave type on this path, no label."""
    grouped: dict[int, list[dict]] = {}
    for r in _transaction_rows(db, params):
        grouped.setdefault(r["employeeId"], []).append(_transaction(r, r["leaveTypeCategory"]))
    return [{"employeeId": gid, "list": entries} for gid, entries in grouped.items()]


# --- Attendance -------------------------------------------------------------

def _muster_rows(db, params, employee_id: Optional[int] = None):
    if employee_id is None:
        return db.execute("SELECT * FROM muster WHERE attendanceDate BETWEEN ? AND ? ORDER BY employeeId, attendanceDate",
                          (params["start"], params["end"]))
    return db.execute("SELECT * FROM muster WHERE employeeId = ? AND attendanceDate BETWEEN ? AND ? "
                      "ORDER BY attendanceDate", (employee_id, params["start"], params["end"]))


def _day_record(r: sqlite3.Row) -> dict:
    return {
        "employee": {"id": r["employeeId"]},
        "summary": {
            "attendanceDate": r["attendanceDate"], "dayType": r["dayType"],
            "shift": {"name": r["shiftName"], "code": r["shiftCode"], "startTime": r["shiftStart"], "endTime": r["shiftEnd"]},
            "firstInTime": r["firstInTime"], "lastOutTime": r["lastOutTime"],
            "totalWorkHrs": r["totalWorkHrs"], "actualWorkHrs": r["actualWorkHrs"],
            "onLeave": bool(r["onLeave"]), "holidayAbsent": bool(r["holidayAbsent"]), "absentReason": r["absentReason"],
        },
        "exceptions": json.loads(r["exceptions"]),
    }


def _muster(db, params, employee_id: int) -> dict:
    return {"period": {"start": params["start"], "end": params["end"]},
            "records": [_day_record(r) for r in _muster_rows(db, params, employee_id)]}


def _all_musters(db, params) -> list[dict]:
    grouped: dict[int, list[dict]] = {}
    for r in _muster_rows(db, params):
        grouped.setdefault(r["employeeId"], []).append(_day_record(r))
    period = {"start": params["start"], "end": params["end"]}
    return [{"employeeId": gid, "period": period, "records": records} for gid, records in grouped.items()]


def _minutes(value: str) -> int:
    hours, minutes = value.split(":")[:2]
    return int(hours) * 60 + int(minutes)


def _insights(db, params, employee_id: int) -> dict:
    """Day counts and averages up to today. The two *Diff averages are the
    percentage difference from a 9h shift / 8h of work: our reading of
    greytHR's undocumented field."""
    rows = [r for r in _muster_rows(db, params, employee_id) if r["attendanceDate"] <= date.today().isoformat()]
    counts = {"P": 0, "A": 0, "H": 0, "L": 0, "O": 0}
    for r in rows:
        code = ("L" if r["onLeave"] else "H" if r["holidayAbsent"] else "O" if r["dayType"] != "Regular"
                else "P" if r["firstInTime"] else "A")
        counts[code] += 1
    issues = [json.loads(r["exceptions"]) for r in rows]

    def average(values: list[int]) -> Optional[int]:
        return round(sum(values) / len(values)) if values else None

    def clock(minutes: Optional[int]) -> Optional[str]:
        return None if minutes is None else f"{minutes // 60:02d}:{minutes % 60:02d}"

    total = average([_minutes(r["totalWorkHrs"]) for r in rows if r["totalWorkHrs"]])
    actual = average([_minutes(r["actualWorkHrs"]) for r in rows if r["actualWorkHrs"]])
    clock_in = average([_minutes(r["firstInTime"][11:]) for r in rows if r["firstInTime"]])
    clock_out = average([_minutes(r["lastOutTime"][11:]) for r in rows if r["lastOutTime"]])
    person = db.execute("SELECT * FROM employees WHERE employeeId = ?", (employee_id,)).fetchone()
    return {
        "averages": [
            {"type": "workHours", "average": clock(total)}, {"type": "actualWorkHours", "average": clock(actual)},
            {"type": "inTime", "average": clock(clock_in)}, {"type": "outTime", "average": clock(clock_out)},
            {"type": "workHoursDiff", "average": round((total - 540) / 5.4) if total else 0},
            {"type": "actualWorkHoursDiff", "average": round((actual - 480) / 4.8) if actual else 0},
        ],
        "days": [
            {"type": "penalty", "days": 0},
            {"type": "lateIn", "days": sum("Late In" in i for i in issues)},
            {"type": "earlyOut", "days": sum("Early Out" in i for i in issues)},
            {"type": "exception", "days": sum(bool(i) for i in issues)},
        ],
        "status": [{"type": code, "days": days} for code, days in counts.items()],
        "startDate": params["start"], "endDate": params["end"],
        "employee": {"id": employee_id, "name": person["name"], "employeeNo": person["employeeNo"],
                     "leftOrg": bool(person["leftorg"]), "empNameAndNumber": None},
    }


def _route(template: str, handler: Callable, is_list: bool = False) -> tuple[re.Pattern, Callable, bool]:
    return re.compile(re.sub(r"\{(\w+)\}", r"(?P<\1>\\d+)", template)), handler, is_list


_ROUTES = [
    _route(config.EMPLOYEES_PATH, _employees, True),
    _route(config.EMPLOYEES_LOOKUP_PATH, _lookup),
    _route(config.BULK_CATEGORIES_PATH, _all_categories, True),
    _route(config.BULK_ORG_TREE_PATH, _all_org_trees, True),
    _route(config.EMPLOYEE_CATEGORIES_PATH, _categories),
    _route(config.EMPLOYEE_ORG_TREE_PATH, _org_tree),
    _route(config.EMPLOYEE_PF_PATH, _pf),
    _route(config.EMPLOYEE_VISA_PATH, _visas),
    _route(config.EMPLOYEE_FAMILY_PATH, _families),
    _route(config.LEAVE_BALANCE_PATH, _balance),
    _route(config.LEAVE_BALANCE_ALL_PATH, _all_balances, True),
    _route(config.LEAVE_TRANSACTIONS_PATH, _transactions),
    _route(config.LEAVE_TRANSACTIONS_ALL_PATH, _all_transactions, True),
    _route(config.ATTENDANCE_MUSTER_PATH, _muster),
    _route(config.ATTENDANCE_MUSTER_ALL_PATH, _all_musters, True),
    _route(config.ATTENDANCE_INSIGHTS_PATH, _insights),
]
