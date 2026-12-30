"""Exact calculations over the HR data: counts, sums, averages, rankings, percentages and probabilities, grouped
and sorted in any combination."""
from __future__ import annotations

import sqlite3
import statistics
from collections import defaultdict
from datetime import date
from typing import Any, Callable, Optional

from app.greythr.attendance_query import _derive_status, _parse_hhmm
from app.greythr.synthetic import LEAVE_TYPE_LABELS

MAX_ROWS = 200
DEFAULT_ROWS = 50
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")

PERSON_FIELDS = {
    "employee_no": "text", "name": "text", "department": "text", "designation": "text", "location": "text",
    "gender": "text", "manager": "text", "joining_date": "date", "joining_year": "number",
    "tenure_years": "number", "previous_experience_years": "number", "total_experience_years": "number",
}
# The fields that describe one row of each dataset, on top of the person's own.
ROW_FIELDS = {
    "employees": {},
    "attendance": {
        "date": "date", "month": "text", "year": "number", "weekday": "text", "status": "text",
        "work_hours": "number", "late": "flag", "early_out": "flag", "missing_punch": "flag",
        "check_in": "time", "check_out": "time", "shift": "text",
    },
    "leave": {
        "leave_type": "text", "start_date": "date", "end_date": "date", "month": "text", "year": "number",
        "weekday": "text", "days": "number", "status": "text", "upcoming": "flag",
    },
    "leave_balance": {
        "leave_type": "text", "year": "number", "granted": "number", "consumed": "number",
        "available": "number", "pending": "number",
    },
}
_FIXED_VALUES = {
    "weekday": WEEKDAYS, "leave_type": tuple(LEAVE_TYPE_LABELS.values()),
    ("attendance", "status"): ("present", "absent", "on_leave", "holiday", "weekend"),
    ("leave", "status"): ("availed", "pending", "cancelled"),
}
# Filtering on a value that doesn't exist is reported, not answered with "0".
_CHECKED_FIELDS = {"department", "designation", "location", "gender", "weekday", "leave_type", "status", "shift"}
_NOTES = {
    "employees": "Current employees only.",
    "attendance": "One row per employee per day, up to today. status is present, absent, on_leave, holiday or weekend; "
                  "a working day is one that is present, absent or on_leave.",
    "leave": "One row per leave request, dated by its first day; days is its full length. Cancelled requests are left "
             "out unless status is filtered on. upcoming means it has not started yet.",
    "leave_balance": "One row per employee per leave type for the year.",
}
_NUMERIC = ("sum", "avg", "median", "min", "max", "stdev", "sum_per_person")
METRICS = ("count", "people", *_NUMERIC, "share_of_total", "rate", "people_rate")


class InvalidRequest(ValueError):
    """The request can't be computed. The message tells the LLM how to fix it."""


# --- Reading rows -----------------------------------------------------------

def _people_in_scope(db: sqlite3.Connection, scope: dict) -> dict[int, dict]:
    where, params = "e.leftorg = 0", []
    if scope.get("employee_no"):
        where, params = where + " AND e.employeeNo = ?", [scope["employee_no"]]
    elif scope.get("manager_no"):
        # Everyone below them at any depth, not including themselves.
        where += """ AND e.employeeId IN (
            WITH RECURSIVE below(id) AS (
                SELECT r.employeeId FROM employees r JOIN employees m ON m.employeeId = r.managerId WHERE m.employeeNo = ?
                UNION SELECT r.employeeId FROM employees r JOIN below ON r.managerId = below.id)
            SELECT id FROM below)"""
        params = [scope["manager_no"]]
    elif scope.get("everyone") is not True:
        raise InvalidRequest("no scope was given")
    rows = db.execute(f"""
        SELECT e.*, m.name AS manager,
               MAX(CASE WHEN c.category = 2 THEN v.valueDesc END) AS department,
               MAX(CASE WHEN c.category = 4 THEN v.valueDesc END) AS location
        FROM employees e LEFT JOIN employees m ON m.employeeId = e.managerId
        LEFT JOIN employee_categories c ON c.employeeId = e.employeeId
        LEFT JOIN category_values v ON v.category = c.category AND v.value = c.value
        WHERE {where} GROUP BY e.employeeId ORDER BY e.employeeId""", params)
    people = {}
    for r in rows:
        tenure = round((date.today() - date.fromisoformat(r["dateOfJoin"])).days / 365.25, 1)
        people[r["employeeId"]] = {
            "employee_no": r["employeeNo"], "name": r["name"], "department": r["department"],
            "designation": r["designation"], "location": r["location"],
            "gender": {"M": "Male", "F": "Female"}.get(r["gender"], r["gender"]), "manager": r["manager"],
            "joining_date": r["dateOfJoin"], "joining_year": int(r["dateOfJoin"][:4]), "tenure_years": tenure,
            "previous_experience_years": r["prevExperience"],
            "total_experience_years": round(tenure + r["prevExperience"], 1),
        }
    if scope.get("department"):
        wanted = scope["department"].strip().lower()
        known = sorted({p["department"] for p in people.values()})
        match = next((d for d in known if d.lower() == wanted), None)
        if match is None:
            raise InvalidRequest(f"there is no department called {scope['department']!r}. Departments: {', '.join(known)}")
        people = {i: p for i, p in people.items() if p["department"] == match}
    return people


def _minutes(stamp: Optional[str]) -> Optional[int]:
    return int(stamp[11:13]) * 60 + int(stamp[14:16]) if stamp else None


def _attendance_rows(db, people, start, end):
    ids = ",".join(str(int(i)) for i in people)  # so one person's year doesn't read everyone's
    for r in db.execute(f"SELECT * FROM muster WHERE employeeId IN ({ids}) AND attendanceDate BETWEEN ? AND ?", (start, end)):
        person = people.get(r["employeeId"])
        if person is None:
            continue
        entry = dict(r)
        status = _derive_status(entry)
        if status == "upcoming":
            continue
        day = r["attendanceDate"]
        yield {**person, "date": day, "month": day[:7], "year": int(day[:4]),
               "weekday": WEEKDAYS[date.fromisoformat(day).weekday()], "status": status,
               "work_hours": _parse_hhmm(r["actualWorkHrs"]), "late": "Late In" in r["exceptions"],
               "early_out": "Early Out" in r["exceptions"], "missing_punch": "Missing" in r["exceptions"],
               "check_in": _minutes(r["firstInTime"]), "check_out": _minutes(r["lastOutTime"]), "shift": r["shiftName"]}


def _leave_rows(db, people, start, end):
    today = date.today().isoformat()
    for r in db.execute("SELECT * FROM leave_transactions WHERE fromDate BETWEEN ? AND ?", (start, end)):
        person = people.get(r["employeeId"])
        if person is None:
            continue
        first = r["fromDate"]
        status = "cancelled" if r["cancelled"] else "availed" if r["leaveTransactionType"] == "Availed" else "pending"
        yield {**person, "leave_type": LEAVE_TYPE_LABELS[r["leaveTypeCategory"]], "start_date": first,
               "end_date": r["toDate"], "month": first[:7], "year": int(first[:4]),
               "weekday": WEEKDAYS[date.fromisoformat(first).weekday()], "days": -r["days"], "status": status,
               "upcoming": first > today}


def _balance_rows(db, people, start, end):
    used: dict[tuple, dict[str, float]] = defaultdict(lambda: {"Availed": 0.0, "Applied": 0.0})
    for r in db.execute("SELECT employeeId, substr(fromDate, 1, 4) AS year, leaveTypeCategory, leaveTransactionType, "
                        "-SUM(days) AS days FROM leave_transactions WHERE cancelled = 0 GROUP BY 1, 2, 3, 4"):
        used[r["employeeId"], int(r["year"]), r["leaveTypeCategory"]][r["leaveTransactionType"]] = r["days"]
    for r in db.execute("SELECT * FROM leave_grants WHERE year BETWEEN ? AND ?", (int(start[:4]), int(end[:4]))):
        person = people.get(r["employeeId"])
        if person is None:
            continue
        taken = used[r["employeeId"], r["year"], r["leaveTypeCategory"]]
        granted = r["openingBalance"] + r["grant"]
        yield {**person, "leave_type": LEAVE_TYPE_LABELS[r["leaveTypeCategory"]], "year": r["year"],
               "granted": granted, "consumed": taken["Availed"], "pending": taken["Applied"],
               "available": granted - taken["Availed"] - r["lapsed"] - r["deducted"] - r["encashed"]}


_READERS: dict[str, Callable] = {
    "employees": lambda db, people, start, end: iter(people.values()),
    "attendance": _attendance_rows, "leave": _leave_rows, "leave_balance": _balance_rows,
}


# --- Checking the request ---------------------------------------------------

_OPERATORS: dict[str, Callable[[Any, Any], bool]] = {
    "eq": lambda a, b: a == b, "neq": lambda a, b: a != b, "gt": lambda a, b: a > b, "gte": lambda a, b: a >= b,
    "lt": lambda a, b: a < b, "lte": lambda a, b: a <= b, "contains": lambda a, b: b in a, "in": lambda a, b: a in b,
}


def _iso(value: Any, name: str) -> str:
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError:
        raise InvalidRequest(f"{name} must be a real date written YYYY-MM-DD, not {value!r}") from None


def _convert(value: Any, kind: str, field: str) -> Any:
    try:
        if kind == "number":
            return float(value)
        if kind == "flag":
            return {"true": True, "yes": True, "1": True, "false": False, "no": False, "0": False}[str(value).lower()]
        if kind == "time":
            hours, minutes = str(value).split(":")[:2]
            return int(hours) * 60 + int(minutes)
    except (KeyError, TypeError, ValueError):
        raise InvalidRequest(f"{value!r} is not a valid {kind} for {field}") from None
    return _iso(value, field) if kind == "date" else str(value).strip().lower()


class _Request:
    """One checked request: knows its dataset's fields and builds row tests."""

    def __init__(self, dataset: str, people: dict[int, dict]) -> None:
        if dataset not in ROW_FIELDS:
            raise InvalidRequest(f"dataset must be one of: {', '.join(ROW_FIELDS)}")
        self.dataset, self.people = dataset, people
        self.fields = {**PERSON_FIELDS, **ROW_FIELDS[dataset]}

    def kind(self, field: Any) -> str:
        if field not in self.fields:
            raise InvalidRequest(f"{self.dataset} has no field {field!r}. Fields: {', '.join(self.fields)}")
        return self.fields[field]

    def _known_value(self, field: str, value: str) -> str:
        """Matches 'sick' to 'Sick Leave', and refuses a value that doesn't exist."""
        known = _FIXED_VALUES.get((self.dataset, field)) or _FIXED_VALUES.get(field)
        if known is None and field in PERSON_FIELDS:
            known = sorted({str(p[field]) for p in self.people.values()})
        if known is None:
            return value
        lowered = [k.lower() for k in known]
        if field == "gender":
            value = {"m": "male", "f": "female"}.get(value, value)
        if value in lowered:
            return value
        partial = [k for k in lowered if value and value in k] if field != "gender" else []
        if len(partial) == 1:
            return partial[0]
        raise InvalidRequest(f"no {field} matches {value!r}. Values: {', '.join(known[:30])}")

    def test(self, filters: Optional[list[dict]]) -> Callable[[dict], bool]:
        checks = []
        for f in filters or []:
            field, operator = f.get("field"), f.get("operator", "eq")
            kind = self.kind(field)
            if operator not in _OPERATORS:
                raise InvalidRequest(f"operator must be one of: {', '.join(_OPERATORS)}")
            if operator == "contains" and kind != "text":
                raise InvalidRequest(f"contains only works on text fields, not {field}")
            raw = f.get("value")
            values = raw if operator == "in" and isinstance(raw, list) else [raw]
            values = [_convert(v, kind, field) for v in values]
            if field in _CHECKED_FIELDS and operator in ("eq", "neq", "in"):
                values = [self._known_value(field, v) for v in values]
            checks.append((field, _OPERATORS[operator], values if operator == "in" else values[0], kind == "text"))

        def passes(row: dict) -> bool:
            for field, compare, wanted, is_text in checks:
                actual = row[field]
                if actual is None or not compare(actual.lower() if is_text else actual, wanted):
                    return False
            return True
        return passes


def _person_only(filters: Optional[list[dict]]) -> list[dict]:
    return [f for f in filters or [] if f.get("field") in PERSON_FIELDS]


# --- Metrics ----------------------------------------------------------------

def _number(value: Optional[float]) -> Any:
    if value is None:
        return None
    value = round(value, 2)
    return int(value) if value == int(value) else value


def _show(value: Any, kind: str) -> Any:
    if value is None:
        return None
    if kind == "time":
        return f"{int(round(value)) // 60:02d}:{int(round(value)) % 60:02d}"
    return _number(value) if kind == "number" else value


def _fraction(part: int, whole: int) -> dict:
    if not whole:
        return {"matching": part, "out_of": 0, "percent": None, "probability": None}
    return {"matching": part, "out_of": whole, "percent": _number(part / whole * 100), "probability": round(part / whole, 4)}


class _Metric:
    """One requested figure. `raw` is used for sorting, `shown` is reported."""

    def __init__(self, spec: dict, request: _Request) -> None:
        self.type, self.field = spec.get("type"), spec.get("field")
        if self.type not in METRICS:
            raise InvalidRequest(f"metric type must be one of: {', '.join(METRICS)}")
        self.kind = "number"
        if self.type == "count" and self.field == "employee_no":
            self.type, spec = "people", {**spec, "name": "people"}  # named so it can't be read as records
        if self.type in ("count", "share_of_total") and self.field:
            self.field_kind = request.kind(self.field)
        if self.type in _NUMERIC:
            self.kind = request.kind(self.field)
            allowed = ("number",) if self.type in ("sum", "sum_per_person", "stdev") else ("number", "time")
            if self.type in ("min", "max"):
                allowed += ("date",)
            if self.kind not in allowed:
                raise InvalidRequest(f"{self.type} needs a {' or '.join(allowed)} field, and {self.field} is not one")
        if self.type in ("rate", "people_rate") and not spec.get("filters"):
            raise InvalidRequest(f"{self.type} needs its own filters, saying which rows count as a match")
        self.matches = request.test(spec.get("filters"))
        self.name = str(spec.get("name") or "_".join(filter(None, (self.type, self.field))))

    def compute(self, rows: list[dict], people: int, total: Optional[float]) -> tuple[Any, Any]:
        if self.type == "rate":
            shown = _fraction(sum(map(self.matches, rows)), len(rows))
            return shown["percent"], shown
        rows = [r for r in rows if self.matches(r)]
        if self.type in ("count", "share_of_total"):
            raw = self.base(rows)
            if self.type == "count":
                return raw, _number(raw)
            percent = raw / total * 100 if total else None
            return percent, {"amount": _number(raw), "total": _number(total), "percent": _number(percent)}
        if self.type in ("people", "people_rate"):
            distinct = len({r["employee_no"] for r in rows})
            if self.type == "people":
                return distinct, distinct
            shown = _fraction(distinct, people)
            return shown["percent"], shown
        values = [r[self.field] for r in rows if r[self.field] is not None]
        if self.type in ("sum", "sum_per_person"):
            raw = sum(values)
            if self.type == "sum_per_person":
                raw = raw / people if people else None
        elif not values or (self.type == "stdev" and len(values) < 2):
            raw = None
        else:
            raw = {"avg": statistics.fmean, "median": statistics.median, "min": min, "max": max,
                   "stdev": statistics.stdev}[self.type](values)
        return raw, _show(raw, self.kind)

    def base(self, rows: list[dict]) -> float:
        """How many rows, or for share_of_total of a number, that field's sum.
        A counted field only counts the rows that have it (or, for a flag, where it is true)."""
        rows = [r for r in rows if self.matches(r)]
        if not self.field:
            return len(rows)
        if self.type == "share_of_total" and self.field_kind == "number":
            return sum(r[self.field] or 0 for r in rows)
        return sum(bool(r[self.field]) if self.field_kind == "flag" else r[self.field] is not None for r in rows)


# --- Entry point ------------------------------------------------------------

def _sort_key(value: Any) -> Any:
    return WEEKDAYS.index(value) if value in WEEKDAYS else value.lower() if isinstance(value, str) else value


def _sorted(items: list, value_of: Callable, descending: bool) -> list:
    """Sorted with "no value" always last, whichever direction is asked for."""
    present = [i for i in items if value_of(i) is not None]
    present.sort(key=lambda i: _sort_key(value_of(i)), reverse=descending)
    return present + [i for i in items if value_of(i) is None]


def _period(dataset: str, start_date: Optional[str], end_date: Optional[str]) -> tuple[str, str]:
    today = date.today()
    start = _iso(start_date, "start_date") if start_date else f"{(end_date or today.isoformat())[:4]}-01-01"
    end = _iso(end_date, "end_date") if end_date else f"{max(start[:4], str(today.year))}-12-31"
    if start > end:
        raise InvalidRequest("start_date is after end_date")
    if dataset == "attendance":
        if start > today.isoformat():
            raise InvalidRequest("attendance only exists up to today, and this period is in the future")
        end = min(end, today.isoformat())
    return start, end


def analyze(
    db: sqlite3.Connection, *, scope: dict, dataset: str, start_date: Optional[str] = None,
    end_date: Optional[str] = None, filters: Optional[list[dict]] = None, group_by: Optional[list[str]] = None,
    metrics: Optional[list[dict]] = None, having: Optional[list[dict]] = None, sort: Optional[dict] = None,
    limit: Optional[int] = None, fields: Optional[list[str]] = None,
) -> dict[str, Any]:
    people = _people_in_scope(db, scope)
    request = _Request(dataset, people)
    start, end = _period(dataset, start_date, end_date)
    sort, limit = sort or {}, max(1, min(int(limit or DEFAULT_ROWS), MAX_ROWS))
    group_by = list(group_by or [])
    for field in group_by:
        request.kind(field)

    passes = request.test(filters)
    if dataset == "leave" and not any(f.get("field") == "status" for f in filters or []):
        rows = [r for r in _READERS[dataset](db, people, start, end) if r["status"] != "cancelled" and passes(r)]
    else:
        rows = [r for r in _READERS[dataset](db, people, start, end) if passes(r)]
    # Everyone the question is about, including people with no matching rows.
    eligible = [p for p in people.values() if request.test(_person_only(filters))(p)]

    result: dict[str, Any] = {"category": "SUCCESS", "dataset": dataset, "people_in_scope": len(eligible),
                              "rows_matched": len(rows), "note": _NOTES[dataset]}
    if dataset != "employees":
        result["period"] = {"start_date": start, "end_date": end}

    if not metrics and not group_by:
        return {**result, **_listing(request, rows, fields, sort, limit)}

    computed = [_Metric(m, request) for m in metrics or [{"type": "count"}]]
    names = [m.name for m in computed]
    if len(set(names)) != len(names) or set(names) & set(group_by):
        raise InvalidRequest("give each metric its own name")
    totals = {m.name: m.base(rows) for m in computed if m.type == "share_of_total"}
    overall = {m.name: m.compute(rows, len(eligible), totals.get(m.name))[1] for m in computed}
    if not group_by:
        return {**result, "overall": overall}

    groups: dict[tuple, list[dict]] = defaultdict(list)
    if all(f in PERSON_FIELDS for f in group_by):
        # So "who took the least leave" can name someone who took none.
        for person in eligible:
            groups[tuple(person[f] for f in group_by)] = []
    for row in rows:
        groups[tuple(row[f] for f in group_by)].append(row)
    person_part = [i for i, f in enumerate(group_by) if f in PERSON_FIELDS]
    headcount: dict[tuple, int] = defaultdict(int)
    for person in eligible:
        headcount[tuple(person[group_by[i]] for i in person_part)] += 1

    table = []
    for key, members in groups.items():
        raw, shown = {}, dict(zip(group_by, key))
        if "employee_no" in group_by and "name" not in group_by:
            shown["name"] = next(p["name"] for p in eligible if p["employee_no"] == shown["employee_no"])
        for metric in computed:
            raw[metric.name], shown[metric.name] = metric.compute(
                members, headcount[tuple(key[i] for i in person_part)], totals.get(metric.name))
        table.append({"raw": {**dict(zip(group_by, key)), **raw}, "shown": shown})

    for rule in having or []:
        if rule.get("metric") not in names or rule.get("operator") not in ("eq", "neq", "gt", "gte", "lt", "lte"):
            raise InvalidRequest(f"having needs a metric ({', '.join(names)}) and an operator eq/neq/gt/gte/lt/lte")
        wanted = _convert(rule.get("value"), "number", "having")
        table = [t for t in table if t["raw"][rule["metric"]] is not None
                 and _OPERATORS[rule["operator"]](t["raw"][rule["metric"]], wanted)]

    by_time = next((f for f in ("date", "month", "year", "weekday", "joining_year") if f in group_by), None)
    by = sort.get("by") or by_time or names[0]
    if by not in names and by not in group_by:
        raise InvalidRequest(f"sort by one of: {', '.join(names + group_by)}")
    descending = sort.get("direction", "desc" if by in names else "asc") == "desc"
    table = _sorted(table, lambda t: t["raw"][by], descending)
    if by in names:
        previous = rank = None
        for position, entry in enumerate(table, start=1):
            if rank is None or entry["raw"][by] != previous:
                previous, rank = entry["raw"][by], position
            entry["shown"] = {"rank": rank, **entry["shown"]}
    result.update(overall=overall, group_count=len(table), sorted_by=f"{by} {'descending' if descending else 'ascending'}",
                  groups=[t["shown"] for t in table[:limit]])
    if len(table) > limit:
        cut = table[limit - 1]["raw"][by]
        result["more_groups_not_shown"] = len(table) - limit
        ties = sum(t["raw"][by] == cut for t in table[limit:])
        if ties and by in names:
            result["also_tied_with_last_shown"] = ties
    return result


def _listing(request: _Request, rows: list[dict], fields: Optional[list[str]], sort: dict, limit: int) -> dict:
    columns = list(fields or ["employee_no", "name", "department", *ROW_FIELDS[request.dataset]])
    for field in columns + ([sort["by"]] if sort.get("by") else []):
        request.kind(field)
    if sort.get("by"):
        rows = _sorted(rows, lambda r: r[sort["by"]], sort.get("direction") == "desc")
    listing: dict[str, Any] = {"rows": [{f: _show(r[f], request.kind(f)) for f in columns} for r in rows[:limit]]}
    if len(rows) > limit:
        listing["more_rows_not_shown"] = len(rows) - limit
    return listing
