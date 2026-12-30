"""Builds the synthetic HR database (SQLite) that replaces the live greytHR API."""
from __future__ import annotations

import argparse
import calendar
import json
import os
import random
import sqlite3
from contextlib import closing
from datetime import date, datetime, time, timedelta
from pathlib import Path

from libs.synthetic_org import SEED, people

DEFAULT_DB_PATH = Path(__file__).resolve().parents[2] / "data" / "synthetic_hr.db"

# greytHR's numeric code -> label, and days granted per year.
LEAVE_TYPES = {1: ("Casual Leave", 12), 2: ("Sick Leave", 8), 3: ("Earned Leave", 15)}
LEAVE_TYPE_LABELS = {code: label for code, (label, _) in LEAVE_TYPES.items()}
_REASONS = {1: ("Personal work", "Family function", "House shifting"),
            2: ("Fever", "Medical appointment", "Not feeling well"),
            3: ("Vacation", "Travelling home", "Family trip")}
_HOLIDAYS = {(1, 1), (1, 26), (5, 1), (8, 15), (10, 2), (11, 1), (12, 25)}
_CATEGORIES = {1: "Designation", 2: "Department", 3: "Cost Center", 4: "Work Location", 5: "Shift"}
_SHIFTS = (("General", "GEN", 9, 18), ("Morning", "MOR", 7, 16))

_SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE employees (
    employeeId INTEGER PRIMARY KEY, employeeNo TEXT NOT NULL UNIQUE COLLATE NOCASE, name TEXT NOT NULL,
    designation TEXT, email TEXT, dateOfJoin TEXT, gender TEXT, dateOfBirth TEXT,
    leftorg INTEGER NOT NULL DEFAULT 0, prevExperience REAL, probationPeriod INTEGER,
    managerId INTEGER REFERENCES employees(employeeId), leavingDate TEXT);
CREATE TABLE category_values (
    category INTEGER, value INTEGER, categoryDesc TEXT NOT NULL, valueDesc TEXT NOT NULL,
    PRIMARY KEY (category, value));
CREATE TABLE employee_categories (
    employeeId INTEGER REFERENCES employees, category INTEGER, value INTEGER,
    PRIMARY KEY (employeeId, category));
CREATE TABLE pf (employeeId INTEGER PRIMARY KEY REFERENCES employees, pfEligible INTEGER NOT NULL, uan TEXT);
CREATE TABLE visas (employeeId INTEGER REFERENCES employees, visaNo TEXT, country TEXT);
CREATE TABLE families (
    id INTEGER PRIMARY KEY, employeeId INTEGER REFERENCES employees, name TEXT NOT NULL, relationId INTEGER);
CREATE TABLE leave_grants (
    employeeId INTEGER REFERENCES employees, year INTEGER, leaveTypeCategory INTEGER,
    openingBalance REAL NOT NULL, "grant" REAL NOT NULL, lapsed REAL NOT NULL DEFAULT 0,
    deducted REAL NOT NULL DEFAULT 0, encashed REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (employeeId, year, leaveTypeCategory));
CREATE TABLE leave_transactions (
    id INTEGER PRIMARY KEY, employeeId INTEGER REFERENCES employees, leaveTypeCategory INTEGER NOT NULL,
    fromDate TEXT NOT NULL, toDate TEXT NOT NULL, days REAL NOT NULL, reason TEXT,
    cancelled INTEGER NOT NULL DEFAULT 0, leaveTransactionType TEXT NOT NULL);
CREATE INDEX leave_by_employee ON leave_transactions (employeeId, fromDate);
CREATE TABLE muster (
    employeeId INTEGER REFERENCES employees, attendanceDate TEXT, dayType TEXT NOT NULL,
    shiftName TEXT, shiftCode TEXT, shiftStart TEXT, shiftEnd TEXT, firstInTime TEXT, lastOutTime TEXT,
    totalWorkHrs TEXT, actualWorkHrs TEXT, onLeave INTEGER NOT NULL, holidayAbsent INTEGER NOT NULL,
    absentReason TEXT, exceptions TEXT NOT NULL,
    PRIMARY KEY (employeeId, attendanceDate)) WITHOUT ROWID;
CREATE INDEX muster_by_date ON muster (attendanceDate);
"""


def db_path() -> Path:
    return Path(os.getenv("SYNTHETIC_HR_DB") or DEFAULT_DB_PATH)


def connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path, timeout=30)
    connection.row_factory = sqlite3.Row
    return connection


def _days(start: date, end: date):
    while start <= end:
        yield start
        start += timedelta(days=1)


def _is_working_day(day: date) -> bool:
    return day.weekday() < 5 and (day.month, day.day) not in _HOLIDAYS


def _hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


# --- employees (written once) ----------------------------------------------

def _add_employees(db: sqlite3.Connection, today: date) -> None:
    rng = random.Random(f"{SEED}:employees")
    ids = {p.employee_no: i for i, p in enumerate(people(), start=1)}
    codes: dict[tuple[int, str], int] = {}
    for person in people():
        gid = ids[person.employee_no]
        senior = person.role in ("executive", "hod", "manager") or "Head" in person.designation
        tenure_days = rng.randint(5 * 365, 12 * 365) if senior else rng.randint(30, 8 * 365)
        joined = today - timedelta(days=tenure_days)
        born = joined - timedelta(days=rng.randint(30, 42) * 365 if senior else rng.randint(22, 34) * 365)
        # A few ordinary staff have left, so "inactive" is exercised too.
        left = not senior and person.role == "employee" and tenure_days > 500 and rng.random() < 0.06
        leaving = (today - timedelta(days=rng.randint(20, 300))).isoformat() if left else None
        db.execute(
            "INSERT INTO employees VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (gid, person.employee_no, person.name, person.designation,
             f"{person.name.lower().replace(' ', '.')}@example.com", joined.isoformat(), person.gender,
             born.isoformat(), left, round(rng.uniform(8, 15) if senior else rng.uniform(0, 6), 1), 90,
             ids.get(person.manager_no), leaving),
        )
        labels = {1: person.designation, 2: person.department, 3: f"CC-{person.department}", 4: person.location,
                  5: _SHIFTS[gid % 5 == 0][0]}
        for category, label in labels.items():
            if (category, label) not in codes:
                codes[category, label] = 1 + sum(1 for c, _ in codes if c == category)
                db.execute("INSERT INTO category_values VALUES (?,?,?,?)",
                           (category, codes[category, label], _CATEGORIES[category], label))
            db.execute("INSERT INTO employee_categories VALUES (?,?,?)", (gid, category, codes[category, label]))
        eligible = rng.random() < 0.9
        db.execute("INSERT INTO pf VALUES (?,?,?)",
                   (gid, eligible, str(rng.randint(10**11, 10**12 - 1)) if eligible else None))
        if rng.random() < 0.1:
            db.execute("INSERT INTO visas VALUES (?,?,?)", (gid, f"V{rng.randint(10**6, 10**7 - 1)}", "US"))
        if rng.random() < 0.6:
            db.execute("INSERT INTO families (employeeId, name, relationId) VALUES (?,?,?)",
                       (gid, f"{rng.choice(('Asha', 'Ravi', 'Leela', 'Mohan'))} {person.name.split()[-1]}", 2))


# --- leave (one year at a time) --------------------------------------------

def _add_leave_year(db: sqlite3.Connection, year: int, today: date) -> None:
    for employee in db.execute("SELECT * FROM employees").fetchall():
        gid = employee["employeeId"]
        rng = random.Random(f"{SEED}:leave:{gid}:{year}")
        first = max(date(year, 1, 1), date.fromisoformat(employee["dateOfJoin"]))
        last = min(date(year, 12, 31), date.fromisoformat(employee["leavingDate"] or "9999-12-31"))
        if first > last:
            continue
        share = (13 - first.month) / 12
        remaining = {}
        for code, (_, days) in LEAVE_TYPES.items():
            opening = float(rng.randint(0, 6)) if code == 3 and first == date(year, 1, 1) else 0.0
            grant = float(round(days * share))
            remaining[code] = opening + grant
            db.execute('INSERT INTO leave_grants (employeeId, year, leaveTypeCategory, openingBalance, "grant") '
                       "VALUES (?,?,?,?,?)", (gid, year, code, opening, grant))
        # At most one request a month, so requests can never overlap.
        for month in range(first.month, last.month + 1):
            if rng.random() > 0.6:
                continue
            code = rng.choices((1, 2, 3), (5, 3, 3))[0]
            length = rng.randint(3, 6) if code == 3 else rng.randint(1, 2)
            start = date(year, month, rng.randint(1, 20))
            taken = [d for d in _days(start, start + timedelta(days=9)) if _is_working_day(d)][:length]
            if taken[0] < first or taken[-1] > last or remaining[code] < len(taken):
                continue
            cancelled = rng.random() < 0.06
            # Leave still ahead of us is sometimes awaiting approval.
            pending = taken[0] > today and rng.random() < 0.5
            if not cancelled:
                remaining[code] -= len(taken)
            db.execute(
                "INSERT INTO leave_transactions (employeeId, leaveTypeCategory, fromDate, toDate, days, reason, "
                "cancelled, leaveTransactionType) VALUES (?,?,?,?,?,?,?,?)",
                (gid, code, taken[0].isoformat(), taken[-1].isoformat(), -float(len(taken)),
                 rng.choice(_REASONS[code]), cancelled, "Applied" if pending else "Availed"),
            )


# --- attendance (any range of days) ----------------------------------------

def _add_attendance(db: sqlite3.Connection, start: date, end: date, today: date) -> None:
    on_leave = {
        (t["employeeId"], day.isoformat())
        for t in db.execute("SELECT * FROM leave_transactions WHERE cancelled = 0 AND leaveTransactionType = 'Availed' "
                            "AND toDate >= ? AND fromDate <= ?", (start.isoformat(), end.isoformat()))
        for day in _days(date.fromisoformat(t["fromDate"]), date.fromisoformat(t["toDate"]))
    }
    rows = []
    for employee in db.execute("SELECT * FROM employees").fetchall():
        gid = employee["employeeId"]
        name, code, start_hour, end_hour = _SHIFTS[gid % 5 == 0]
        first = max(start, date.fromisoformat(employee["dateOfJoin"]))
        last = min(end, date.fromisoformat(employee["leavingDate"] or "9999-12-31"))
        for day in _days(first, last):
            rng = random.Random(f"{SEED}:muster:{gid}:{day}")
            iso = day.isoformat()
            midnight = datetime.combine(day, time())
            holiday = (day.month, day.day) in _HOLIDAYS
            leave = _is_working_day(day) and (gid, iso) in on_leave
            day_type = {5: "OffDay", 6: "RestDay"}.get(day.weekday(), "Regular")
            clock_in = clock_out = total = actual = None
            exceptions: list[str] = []
            # Future days exist without punches, as greytHR pre-fills them.
            if _is_working_day(day) and not leave and day <= today and rng.random() > 0.02:
                in_minute = start_hour * 60 + round(rng.gauss(2, 12))
                out_minute = end_hour * 60 + round(rng.gauss(12, 20))
                clock_in = (midnight + timedelta(minutes=in_minute)).isoformat()
                if in_minute > start_hour * 60 + 15:
                    exceptions.append("Late In")
                if day == today:
                    pass  # still at work: no clock-out yet
                elif rng.random() < 0.02:
                    exceptions.append("Missing out punch")
                else:
                    clock_out = (midnight + timedelta(minutes=out_minute)).isoformat()
                    total = _hhmm(out_minute - in_minute)
                    actual = _hhmm(out_minute - in_minute - rng.randint(40, 75))
                    if out_minute < end_hour * 60 - 15:
                        exceptions.append("Early Out")
            rows.append((
                gid, iso, day_type, name, code, f"{iso}T{start_hour:02d}:00:00", f"{iso}T{end_hour:02d}:00:00",
                clock_in, clock_out, total, actual, leave, holiday, None, json.dumps(exceptions),
            ))
    db.executemany(f"INSERT OR REPLACE INTO muster VALUES ({','.join('?' * 15)})", rows)


# --- entry points -----------------------------------------------------------

def _month_end(day: date) -> date:
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def _set_as_of(db: sqlite3.Connection, today: date) -> None:
    db.execute("INSERT OR REPLACE INTO meta VALUES ('as_of', ?)", (today.isoformat(),))


def build(path: Path, today: date | None = None) -> None:
    """Creates the database from scratch: last year and this year."""
    today = today or date.today()
    path.parent.mkdir(parents=True, exist_ok=True)
    # Built beside the real file and swapped in, so a crash leaves no half-built database.
    partial = path.with_name(f"{path.name}.{os.getpid()}.partial")
    partial.unlink(missing_ok=True)
    with closing(connect(partial)) as db, db:
        db.executescript(_SCHEMA)
        _add_employees(db, today)
        for year in (today.year - 1, today.year, today.year + 1):
            _add_leave_year(db, year, today)
        _add_attendance(db, date(today.year - 1, 1, 1), _month_end(today), today)
        _set_as_of(db, today)
    os.replace(partial, path)


def bring_up_to_date(path: Path, today: date | None = None) -> None:
    """Fills in the days since the last run. Does nothing if already current."""
    today = today or date.today()
    with closing(connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        as_of = date.fromisoformat(db.execute("SELECT value FROM meta WHERE key = 'as_of'").fetchone()[0])
        if as_of >= today:
            return
        db.execute("UPDATE leave_transactions SET leaveTransactionType = 'Availed' "
                   "WHERE leaveTransactionType = 'Applied' AND fromDate <= ?", (today.isoformat(),))
        newest = db.execute("SELECT MAX(year) FROM leave_grants").fetchone()[0]
        for year in range(newest + 1, today.year + 2):
            _add_leave_year(db, year, today)
        # From as_of itself: that day was recorded while still in progress.
        _add_attendance(db, as_of, _month_end(today), today)
        _set_as_of(db, today)


def ensure(path: Path) -> None:
    bring_up_to_date(path) if path.exists() else build(path)


def main() -> None:
    parser = argparse.ArgumentParser(description="Create or update the synthetic HR database.")
    parser.add_argument("--rebuild", action="store_true", help="discard the current database and start again")
    path = db_path()
    build(path) if parser.parse_args().rebuild else ensure(path)
    with closing(connect(path)) as db:
        for table in ("employees", "leave_transactions", "muster"):
            print(f"{table}: {db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]:,} rows")
    print(path)


if __name__ == "__main__":
    main()
