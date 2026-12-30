"""attendance_query.py -- GreytHR-backed attendance engine (muster-based),
GET-only phase 1."""
import calendar
from datetime import date as _date
from datetime import timedelta

import pytest

from app.greythr import attendance_query
from app.greythr import config as greythr_config
from libs.resilience.single_flight import SingleFlight

ROSTER = [
    {
        "employeeId": 1, "employeeNo": "E1", "name": "Alice", "designation": "Eng", "email": "a@x.com",
        "dateOfJoin": "2020-01-01", "gender": "F", "dateOfBirth": "1990-01-01", "leftorg": False,
        "yearsInJob": None, "yearsInService": None, "relevantExperience": None, "prevExperience": None,
        "probationPeriod": 90,
    },
]


def _muster_entry(attendance_date, **overrides):
    summary = {
        "attendanceDate": attendance_date, "dayType": "Regular",
        "shift": {"name": "General", "startTime": f"{attendance_date}T09:00:00", "endTime": f"{attendance_date}T18:00:00"},
        "firstInTime": f"{attendance_date}T09:05:00", "lastOutTime": f"{attendance_date}T18:10:00",
        "totalWorkHrs": "09:05", "actualWorkHrs": "09:00",
        "onLeave": False, "holidayAbsent": False, "absentReason": None,
    }
    summary.update(overrides)
    return {"employee": {"id": 1}, "summary": summary, "exceptions": []}


class FakeClient:
    def __init__(self, muster_records=None, insights_response=None):
        self.muster_records = muster_records if muster_records is not None else []
        self.insights_response = insights_response
        self.calls = []
        self.single_flight = SingleFlight()

    async def get(self, path, params=None):
        self.calls.append((path, params))
        if path == greythr_config.EMPLOYEES_PATH:
            page, size = params["page"], params["size"]
            chunk = ROSTER[page * size:(page + 1) * size]
            return {"data": chunk, "pages": {"hasNext": (page + 1) * size < len(ROSTER)}}
        if "insights" in path:
            return self.insights_response
        if "muster" in path:
            return {"period": None, "records": self.muster_records}
        raise AssertionError(f"unexpected path {path}")

    async def get_paginated(self, path, params=None, page_size=200):
        rows, page = [], 0
        while True:
            body = await self.get(path, params={**(params or {}), "page": page, "size": page_size})
            rows.extend(body.get("data", []))
            if not body.get("pages", {}).get("hasNext"):
                break
            page += 1
        return rows


@pytest.mark.asyncio
async def test_get_daily_maps_a_regular_present_day():
    client = FakeClient(muster_records=[_muster_entry("2026-08-03")])
    result = await attendance_query.get_daily(client, "E1", "2026-08-03")
    assert result["category"] == "SUCCESS"
    assert result["record"]["status"] == "present"
    assert result["record"]["check_in"] == "2026-08-03T09:05:00"
    assert result["record"]["work_hours"] == 9.0


@pytest.mark.asyncio
async def test_get_daily_not_found_for_unknown_employee():
    client = FakeClient()
    result = await attendance_query.get_daily(client, "NOPE", "2026-08-03")
    assert result["category"] == "NOT_FOUND"


def test_status_derivation_on_leave_holiday_weekend_absent():
    assert attendance_query._derive_status({"onLeave": True}) == "on_leave"
    assert attendance_query._derive_status({"holidayAbsent": True}) == "holiday"
    assert attendance_query._derive_status({"dayType": "RestDay"}) == "weekend"
    assert attendance_query._derive_status({"absentReason": "sick"}) == "absent"
    assert attendance_query._derive_status({"firstInTime": None, "lastOutTime": None}) == "absent"
    assert attendance_query._derive_status({"firstInTime": "x", "lastOutTime": "y"}) == "present"


# future-date fix.

def test_status_derivation_future_date_with_no_punches_is_upcoming_not_absent():
    far_future = (_date.today() + timedelta(days=30)).isoformat()
    assert attendance_query._derive_status({
        "attendanceDate": far_future, "firstInTime": None, "lastOutTime": None,
    }) == "upcoming"


def test_status_derivation_past_date_with_no_punches_is_still_absent():
    """Regression guard for the opposite direction -- a genuine PAST date
    with no punch data must still report "absent", unchanged."""
    past = (_date.today() - timedelta(days=10)).isoformat()
    assert attendance_query._derive_status({
        "attendanceDate": past, "firstInTime": None, "lastOutTime": None,
    }) == "absent"


def test_status_derivation_today_with_no_punches_is_still_absent():
    """Today itself is not "future" -- someone who genuinely hasn't punched
    in yet today is still "absent" for that day so far, not "upcoming"."""
    today = _date.today().isoformat()
    assert attendance_query._derive_status({
        "attendanceDate": today, "firstInTime": None, "lastOutTime": None,
    }) == "absent"


def test_status_derivation_future_date_on_leave_still_reports_on_leave():
    """A future date's OTHER signals (approved leave, holiday, scheduled
    rest day) are legitimately knowable in advance -- only the "no punch
    data yet" fallback changes for a future date, nothing else."""
    far_future = (_date.today() + timedelta(days=30)).isoformat()
    assert attendance_query._derive_status({
        "attendanceDate": far_future, "onLeave": True, "firstInTime": None, "lastOutTime": None,
    }) == "on_leave"


@pytest.mark.asyncio
async def test_get_monthly_counts_future_days_as_upcoming_not_absent():
    """Integration-level: a month spanning today must not silently inflate
    absent_days with days that haven't happened yet."""
    today = _date.today()
    this_month = f"{today.year:04d}-{today.month:02d}"
    last_day = calendar.monthrange(today.year, today.month)[1]
    future_day = min(today.day + 5, last_day)
    if future_day <= today.day:
        pytest.skip("no future day left in the current month to test against")
    future_date = f"{this_month}-{future_day:02d}"

    client = FakeClient(muster_records=[
        _muster_entry(future_date, firstInTime=None, lastOutTime=None, actualWorkHrs="00:00"),
    ])

    result = await attendance_query.get_monthly(client, "E1", this_month)

    assert result["summary"]["upcoming_days"] == 1
    assert result["summary"]["absent_days"] == 0


def test_parse_hhmm():
    assert attendance_query._parse_hhmm("09:30") == 9.5
    assert attendance_query._parse_hhmm(None) is None
    assert attendance_query._parse_hhmm("") is None


@pytest.mark.asyncio
async def test_get_working_hours_sums_across_range():
    client = FakeClient(muster_records=[
        _muster_entry("2026-08-03", actualWorkHrs="08:00"),
        _muster_entry("2026-08-04", actualWorkHrs="09:00"),
    ])
    result = await attendance_query.get_working_hours(client, "E1", "2026-08-03", "2026-08-04")
    assert result["total_working_hours"] == 17.0
    assert len(result["daily"]) == 2


@pytest.mark.asyncio
async def test_get_monthly_computes_summary_rollup():
    client = FakeClient(muster_records=[
        _muster_entry("2026-08-01"),
        _muster_entry("2026-08-02", firstInTime=None, lastOutTime=None, actualWorkHrs="00:00", absentReason="Absent"),
    ])
    result = await attendance_query.get_monthly(client, "E1", "2026-08")
    assert result["summary"]["present_days"] == 1
    assert result["summary"]["absent_days"] == 1


class _MultiEmployeeFakeClient:
    """Own FakeClient variant for get_bulk_attendance_summary -- backs the "All employees - Attendance Muster"
    GreytHR GET endpoint."""
    def __init__(self, roster, bulk_groups):
        self.roster = roster
        self.bulk_groups = bulk_groups
        self.calls = []
        self.single_flight = SingleFlight()

    async def get(self, path, params=None):
        self.calls.append((path, params))
        if path == greythr_config.EMPLOYEES_PATH:
            page, size = params["page"], params["size"]
            chunk = self.roster[page * size:(page + 1) * size]
            return {"data": chunk, "pages": {"hasNext": (page + 1) * size < len(self.roster)}}
        if path == greythr_config.ATTENDANCE_MUSTER_ALL_PATH:
            page, size = params["page"], params["size"]
            chunk = self.bulk_groups[page * size:(page + 1) * size]
            return {"data": chunk, "pages": {"hasNext": (page + 1) * size < len(self.bulk_groups)}}
        raise AssertionError(f"unexpected path {path}")

    async def get_paginated(self, path, params=None, page_size=200):
        rows, page = [], 0
        while True:
            body = await self.get(path, params={**(params or {}), "page": page, "size": page_size})
            rows.extend(body.get("data", []))
            if not body.get("pages", {}).get("hasNext"):
                break
            page += 1
        return rows


def _roster_row(gid, employee_no):
    return {
        "employeeId": gid, "employeeNo": employee_no, "name": f"Employee {employee_no}", "designation": "Eng",
        "email": f"{employee_no}@x.com", "dateOfJoin": "2020-01-01", "gender": "F", "dateOfBirth": "1990-01-01",
        "leftorg": False, "yearsInJob": None, "yearsInService": None, "relevantExperience": None,
        "prevExperience": None, "probationPeriod": 90,
    }


def _bulk_muster_group(gid, attendance_date, **overrides):
    """One per-employee group, wrapping a single day record -- matches the
    LIVE-CONFIRMED shape (see _MultiEmployeeFakeClient's own docstring)."""
    return {"employeeId": gid, "period": None, "records": [_muster_entry(attendance_date, **overrides)]}


@pytest.mark.asyncio
async def test_get_bulk_attendance_summary_aggregates_mixed_statuses():
    """Confirmed live 2026-09-13 (per user-supplied GreytHR API specification): "Show attendance summary by
    department" is answered by the "All employees - Attendance Muster" GET endpoint."""
    roster = [_roster_row(1, "E1"), _roster_row(2, "E2")]
    bulk_groups = [
        _bulk_muster_group(1, "2026-08-20"),
        _bulk_muster_group(2, "2026-08-20", firstInTime=None, lastOutTime=None, actualWorkHrs="00:00", absentReason="Absent"),
    ]
    client = _MultiEmployeeFakeClient(roster, bulk_groups)

    result = await attendance_query.get_bulk_attendance_summary(client, ["E1", "E2"], "2026-08-20")

    assert result["category"] == "SUCCESS"
    assert result["summary"]["present"] == 1
    assert result["summary"]["absent"] == 1
    assert {e["employee_no"]: e["status"] for e in result["entries"]} == {"E1": "present", "E2": "absent"}
    muster_calls = [c for c in client.calls if c[0] == greythr_config.ATTENDANCE_MUSTER_ALL_PATH]
    assert len(muster_calls) == 1


@pytest.mark.asyncio
async def test_get_bulk_attendance_summary_handles_unknown_employee():
    roster = [_roster_row(1, "E1")]
    client = _MultiEmployeeFakeClient(roster, [_bulk_muster_group(1, "2026-08-20")])

    result = await attendance_query.get_bulk_attendance_summary(client, ["E1", "NOPE"], "2026-08-20")

    assert result["summary"]["present"] == 1
    assert result["summary"]["unknown"] == 1


@pytest.mark.asyncio
async def test_get_bulk_attendance_summary_follows_pagination_across_multiple_pages(monkeypatch):
    """LIVE-CONFIRMED 2026-09-15: this endpoint genuinely paginates (25 per page against the real tenant) -- a
    single, unpaginated client.get() call silently returned only page 1, dropping every employee on a later
    page."""
    monkeypatch.setattr(attendance_query, "DEFAULT_PAGE_SIZE", 1)
    roster = [_roster_row(i, f"E{i}") for i in range(1, 4)]
    bulk_groups = [_bulk_muster_group(i, "2026-08-20") for i in range(1, 4)]
    client = _MultiEmployeeFakeClient(roster, bulk_groups)

    result = await attendance_query.get_bulk_attendance_summary(client, ["E1", "E2", "E3"], "2026-08-20")

    assert {e["employee_no"]: e["status"] for e in result["entries"]} == {
        "E1": "present", "E2": "present", "E3": "present",
    }


@pytest.mark.asyncio
async def test_get_bulk_attendance_summary_empty_list_is_success_not_error():
    client = _MultiEmployeeFakeClient([], [])
    result = await attendance_query.get_bulk_attendance_summary(client, [], "2026-08-20")
    assert result == {"category": "SUCCESS", "date": "2026-08-20", "summary": {}, "entries": []}
    assert client.calls == []  # no network call at all for an empty target list


# get_team_attendance_summary.

def _multi_day_group(gid, *day_entries: tuple[str, dict]) -> dict:
    """One per-employee bulk-Muster group with MULTIPLE day records --
    each item is (attendance_date, overrides) passed to _muster_entry."""
    return {
        "employeeId": gid, "period": None,
        "records": [_muster_entry(date, **overrides) for date, overrides in day_entries],
    }


def test_calendar_day_count_single_day():
    assert attendance_query._calendar_day_count("2026-08-20", "2026-08-20") == 1


def test_calendar_day_count_across_month_boundary():
    assert attendance_query._calendar_day_count("2026-01-01", "2026-02-28") == 59


def test_calendar_day_count_malformed_dates_returns_zero():
    assert attendance_query._calendar_day_count("not-a-date", "2026-08-20") == 0


@pytest.mark.asyncio
async def test_get_team_attendance_summary_single_day_matches_bulk_summary_semantics():
    """Over a single-day range, status totals must agree with get_bulk_attendance_summary's own well-established
    present/absent counting."""
    roster = [_roster_row(1, "E1"), _roster_row(2, "E2")]
    bulk_groups = [
        _bulk_muster_group(1, "2026-08-20"),
        _bulk_muster_group(2, "2026-08-20", firstInTime=None, lastOutTime=None, actualWorkHrs="00:00", absentReason="Absent"),
    ]
    client = _MultiEmployeeFakeClient(roster, bulk_groups)

    result = await attendance_query.get_team_attendance_summary(client, ["E1", "E2"], "2026-08-20", "2026-08-20")

    assert result["category"] == "SUCCESS"
    assert result["status_totals"] == {"present": 1, "absent": 1}
    assert result["authorized_team_size"] == 2
    assert result["employees_with_records"] == 2
    assert result["employees_missing_records"] == []


@pytest.mark.asyncio
async def test_get_team_attendance_summary_aggregates_multiple_days_per_employee():
    roster = [_roster_row(1, "E1")]
    bulk_groups = [_multi_day_group(1,
        ("2026-08-20", {}),
        ("2026-08-21", {}),
        ("2026-08-22", {"firstInTime": None, "lastOutTime": None, "actualWorkHrs": "00:00", "absentReason": "Absent"}),
    )]
    client = _MultiEmployeeFakeClient(roster, bulk_groups)

    result = await attendance_query.get_team_attendance_summary(client, ["E1"], "2026-08-20", "2026-08-22")

    assert result["status_totals"] == {"present": 2, "absent": 1}
    emp = result["employees"][0]
    assert emp["employee_no"] == "E1"
    assert emp["records_found"] == 3
    assert emp["expected_days"] == 3
    assert emp["status_counts"] == {"present": 2, "absent": 1}


@pytest.mark.asyncio
async def test_get_team_attendance_summary_spans_a_multi_month_range():
    roster = [_roster_row(1, "E1")]
    bulk_groups = [_multi_day_group(1, ("2026-01-15", {}), ("2026-02-15", {}))]
    client = _MultiEmployeeFakeClient(roster, bulk_groups)

    result = await attendance_query.get_team_attendance_summary(client, ["E1"], "2026-01-01", "2026-02-28")

    assert result["status_totals"] == {"present": 2}
    assert result["employees"][0]["expected_days"] == 59


@pytest.mark.asyncio
async def test_get_team_attendance_summary_per_employee_totals_support_ranking():
    roster = [_roster_row(1, "E1"), _roster_row(2, "E2")]
    bulk_groups = [
        _multi_day_group(1, ("2026-08-20", {}), ("2026-08-21", {})),
        _multi_day_group(2,
            ("2026-08-20", {"firstInTime": None, "lastOutTime": None, "actualWorkHrs": "00:00", "absentReason": "Absent"}),
            ("2026-08-21", {"firstInTime": None, "lastOutTime": None, "actualWorkHrs": "00:00", "absentReason": "Absent"}),
        ),
    ]
    client = _MultiEmployeeFakeClient(roster, bulk_groups)

    result = await attendance_query.get_team_attendance_summary(client, ["E1", "E2"], "2026-08-20", "2026-08-21")

    by_absent = {e["employee_no"]: e["status_counts"].get("absent", 0) for e in result["employees"]}
    ranked = sorted(by_absent.items(), key=lambda kv: kv[1], reverse=True)
    assert ranked[0] == ("E2", 2)


@pytest.mark.asyncio
async def test_get_team_attendance_summary_missing_records_not_treated_as_absent():
    """An employee with NO group at all in the bulk response is MISSING
    data, never silently folded into "absent"."""
    roster = [_roster_row(1, "E1"), _roster_row(2, "E2")]
    bulk_groups = [_bulk_muster_group(1, "2026-08-20")]  # E2 has no group
    client = _MultiEmployeeFakeClient(roster, bulk_groups)

    result = await attendance_query.get_team_attendance_summary(client, ["E1", "E2"], "2026-08-20", "2026-08-20")

    assert result["employees_missing_records"] == ["E2"]
    assert result["employees_with_records"] == 1
    assert result["status_totals"].get("absent", 0) == 0
    e2 = next(e for e in result["employees"] if e["employee_no"] == "E2")
    assert e2["records_found"] == 0
    assert e2["status_counts"] == {}


@pytest.mark.asyncio
async def test_get_team_attendance_summary_shift_counts_when_shift_present():
    roster = [_roster_row(1, "E1")]
    bulk_groups = [_bulk_muster_group(1, "2026-08-20")]  # default fixture shift: "General"
    client = _MultiEmployeeFakeClient(roster, bulk_groups)

    result = await attendance_query.get_team_attendance_summary(client, ["E1"], "2026-08-20", "2026-08-20")

    assert result["shift_counts"] == [{"shift_name": "General", "shift_code": None, "days": 1}]
    assert result["days_without_shift_data"] == 0
    assert result["employees"][0]["shifts"] == ["General"]


@pytest.mark.asyncio
async def test_get_team_attendance_summary_employee_with_no_shift_assigned():
    roster = [_roster_row(1, "E1")]
    bulk_groups = [_bulk_muster_group(1, "2026-08-20", shift=None)]
    client = _MultiEmployeeFakeClient(roster, bulk_groups)

    result = await attendance_query.get_team_attendance_summary(client, ["E1"], "2026-08-20", "2026-08-20")

    assert result["shift_counts"] == []
    assert result["days_without_shift_data"] == 1
    assert result["employees"][0]["shifts"] == []


@pytest.mark.asyncio
async def test_get_team_attendance_summary_malformed_shift_field_does_not_break_aggregation():
    roster = [_roster_row(1, "E1")]
    bulk_groups = [_bulk_muster_group(1, "2026-08-20", shift="not-a-dict")]
    client = _MultiEmployeeFakeClient(roster, bulk_groups)

    result = await attendance_query.get_team_attendance_summary(client, ["E1"], "2026-08-20", "2026-08-20")

    assert result["category"] == "SUCCESS"
    assert result["shift_counts"] == []
    assert result["days_without_shift_data"] == 1


@pytest.mark.asyncio
async def test_get_team_attendance_summary_average_working_hours_and_basis_days():
    roster = [_roster_row(1, "E1")]
    bulk_groups = [_multi_day_group(1,
        ("2026-08-20", {"actualWorkHrs": "08:00"}),
        ("2026-08-21", {"actualWorkHrs": "10:00"}),
        ("2026-08-22", {"firstInTime": None, "lastOutTime": None, "actualWorkHrs": None, "absentReason": "Absent"}),
    )]
    client = _MultiEmployeeFakeClient(roster, bulk_groups)

    result = await attendance_query.get_team_attendance_summary(client, ["E1"], "2026-08-20", "2026-08-22")

    assert result["average_working_hours"] == 9.0
    assert result["average_working_hours_basis_days"] == 2  # only the 2 days with a parsed work-hours value
    assert result["employees"][0]["average_working_hours"] == 9.0


@pytest.mark.asyncio
async def test_get_team_attendance_summary_no_working_hours_data_is_none_not_zero():
    roster = [_roster_row(1, "E1")]
    bulk_groups = [_bulk_muster_group(
        1, "2026-08-20", firstInTime=None, lastOutTime=None, actualWorkHrs=None, absentReason="Absent",
    )]
    client = _MultiEmployeeFakeClient(roster, bulk_groups)

    result = await attendance_query.get_team_attendance_summary(client, ["E1"], "2026-08-20", "2026-08-20")

    assert result["average_working_hours"] is None
    assert result["average_working_hours_basis_days"] == 0


@pytest.mark.asyncio
async def test_get_team_attendance_summary_empty_employee_list_is_success_not_error():
    client = _MultiEmployeeFakeClient([], [])
    result = await attendance_query.get_team_attendance_summary(client, [], "2026-08-20", "2026-08-20")
    assert result["category"] == "SUCCESS"
    assert result["authorized_team_size"] == 0
    assert result["employees"] == []
    assert client.calls == []  # no network call at all for an empty target list


@pytest.mark.asyncio
async def test_get_team_attendance_summary_malformed_group_missing_records_key():
    roster = [_roster_row(1, "E1")]
    bulk_groups = [{"employeeId": 1, "period": None}]  # no "records" key at all
    client = _MultiEmployeeFakeClient(roster, bulk_groups)

    result = await attendance_query.get_team_attendance_summary(client, ["E1"], "2026-08-20", "2026-08-20")

    assert result["category"] == "SUCCESS"
    assert result["employees_missing_records"] == ["E1"]


@pytest.mark.asyncio
async def test_get_team_attendance_summary_follows_pagination_across_multiple_pages(monkeypatch):
    monkeypatch.setattr(attendance_query, "DEFAULT_PAGE_SIZE", 1)
    roster = [_roster_row(i, f"E{i}") for i in range(1, 4)]
    bulk_groups = [_bulk_muster_group(i, "2026-08-20") for i in range(1, 4)]
    client = _MultiEmployeeFakeClient(roster, bulk_groups)

    result = await attendance_query.get_team_attendance_summary(client, ["E1", "E2", "E3"], "2026-08-20", "2026-08-20")

    assert result["employees_with_records"] == 3
    assert result["status_totals"]["present"] == 3


@pytest.mark.asyncio
async def test_get_team_attendance_summary_deduplicates_a_repeated_day_record():
    """Defensive: the same employee's day record appearing twice (e.g. an
    overlapping page boundary) must be counted ONCE, never double-counted
    into status_totals/average_working_hours."""
    roster = [_roster_row(1, "E1")]
    bulk_groups = [{
        "employeeId": 1, "period": None,
        "records": [_muster_entry("2026-08-20"), _muster_entry("2026-08-20")],
    }]
    client = _MultiEmployeeFakeClient(roster, bulk_groups)

    result = await attendance_query.get_team_attendance_summary(client, ["E1"], "2026-08-20", "2026-08-20")

    assert result["status_totals"] == {"present": 1}
    assert result["employees"][0]["records_found"] == 1


@pytest.mark.asyncio
async def test_get_team_attendance_summary_constant_call_count_at_155_employee_scale():
    """155-employee-scale guard: must never become N+1 -- exactly one
    roster fetch + one bulk-Muster fetch (each possibly paginated, but
    NEVER one call per employee)."""
    roster = [_roster_row(i, f"E{i}") for i in range(1, 156)]
    bulk_groups = [_bulk_muster_group(i, "2026-08-20") for i in range(1, 156)]
    client = _MultiEmployeeFakeClient(roster, bulk_groups)
    employee_nos = [f"E{i}" for i in range(1, 156)]

    result = await attendance_query.get_team_attendance_summary(client, employee_nos, "2026-08-20", "2026-08-20")

    assert result["authorized_team_size"] == 155
    assert result["employees_with_records"] == 155
    # ONE roster page + ONE muster page (DEFAULT_PAGE_SIZE=200 comfortably
    # covers 155 employees in a single page) -- never 155 individual calls.
    assert len(client.calls) == 2


@pytest.mark.asyncio
async def test_get_team_attendance_summary_never_includes_unsupported_metrics():
    roster = [_roster_row(1, "E1")]
    bulk_groups = [_bulk_muster_group(1, "2026-08-20")]
    client = _MultiEmployeeFakeClient(roster, bulk_groups)

    result = await attendance_query.get_team_attendance_summary(client, ["E1"], "2026-08-20", "2026-08-20")

    for forbidden in ("late_in", "lateIn", "early_out", "earlyOut", "exception", "penalty", "percentage", "attendance_percentage"):
        assert forbidden not in result
    assert "late-in" in result["note"]


@pytest.mark.asyncio
async def test_get_exceptions_only_includes_days_with_real_exceptions():
    client = FakeClient(muster_records=[
        {**_muster_entry("2026-08-03"), "exceptions": ["late arrival"]},
        _muster_entry("2026-08-04"),
    ])
    result = await attendance_query.get_exceptions(client, "E1", "2026-08-03", "2026-08-04")
    assert len(result["exceptions"]) == 1
    assert result["exceptions"][0]["date"] == "2026-08-03"


@pytest.mark.asyncio
async def test_get_shift_details():
    client = FakeClient(muster_records=[_muster_entry("2026-08-03")])
    result = await attendance_query.get_shift_details(client, "E1", "2026-08-03")
    assert result["shift"]["shift_name"] == "General"


# get_insights_summary. Fixture is the EXACT real response captured against WMI901/gid 2155,
# 2026-01-01..2026-09-30 -- nothing here is a guessed/invented shape.
_REAL_INSIGHTS_RESPONSE = {
    "averages": [
        {"type": "workHours", "average": "09:05"},
        {"type": "actualWorkHours", "average": "07:56"},
        {"type": "inTime", "average": "09:53"},
        {"type": "outTime", "average": "18:58"},
        {"type": "workHoursDiff", "average": 0},
        {"type": "actualWorkHoursDiff", "average": -2},
    ],
    "days": [
        {"type": "penalty", "days": 0},
        {"type": "lateIn", "days": 64},
        {"type": "earlyOut", "days": 1},
        {"type": "exception", "days": 0},
    ],
    "status": [
        {"type": "P", "days": 153},
        {"type": "H", "days": 5},
        {"type": "L", "days": 3},
        {"type": "O", "days": 64},
    ],
    "startDate": "2026-01-01",
    "endDate": "2026-09-30",
    "employee": {"id": 2155, "name": "Kavin D", "employeeNo": "WMI901", "leftOrg": False, "empNameAndNumber": None},
}


@pytest.mark.asyncio
async def test_get_insights_summary_maps_the_real_captured_response():
    client = FakeClient(insights_response=_REAL_INSIGHTS_RESPONSE)
    result = await attendance_query.get_insights_summary(client, "E1", "2026-01-01", "2026-09-30")
    assert result == {
        "category": "SUCCESS",
        "start_date": "2026-01-01", "end_date": "2026-09-30",
        "status": [
            {"code": "P", "label": "present", "days": 153},
            {"code": "H", "label": "holiday", "days": 5},
            {"code": "L", "label": "leave", "days": 3},
            {"code": "O", "label": "off", "days": 64},
        ],
        "days": {"penalty": 0, "lateIn": 64, "earlyOut": 1, "exception": 0},
        "averages": {
            "workHours": "09:05", "actualWorkHours": "07:56", "inTime": "09:53", "outTime": "18:58",
            "workHoursDiff": 0, "actualWorkHoursDiff": -2,
        },
    }


@pytest.mark.asyncio
async def test_get_insights_summary_forwards_the_exact_date_range_as_query_params():
    client = FakeClient(insights_response=_REAL_INSIGHTS_RESPONSE)
    await attendance_query.get_insights_summary(client, "E1", "2026-01-01", "2026-09-30")
    insights_calls = [c for c in client.calls if "insights" in c[0]]
    assert len(insights_calls) == 1
    path, params = insights_calls[0]
    assert path == greythr_config.ATTENDANCE_INSIGHTS_PATH.format(employee_id=1)
    assert params == {"start": "2026-01-01", "end": "2026-09-30"}


@pytest.mark.asyncio
async def test_get_insights_summary_not_found_for_unknown_employee():
    client = FakeClient(insights_response=_REAL_INSIGHTS_RESPONSE)
    result = await attendance_query.get_insights_summary(client, "NOPE", "2026-01-01", "2026-09-30")
    assert result["category"] == "NOT_FOUND"
    assert all("insights" not in c[0] for c in client.calls)


@pytest.mark.asyncio
async def test_get_insights_summary_malformed_response_is_not_found_not_a_fabricated_success():
    client = FakeClient(insights_response=None)
    result = await attendance_query.get_insights_summary(client, "E1", "2026-01-01", "2026-09-30")
    assert result["category"] == "NOT_FOUND"


@pytest.mark.asyncio
async def test_get_insights_summary_genuinely_empty_response_is_still_success():
    """An empty-but-well-formed response (no status/days/averages at all for
    the range) is an honest empty result, not an error."""
    client = FakeClient(insights_response={"startDate": "2026-01-01", "endDate": "2026-01-02"})
    result = await attendance_query.get_insights_summary(client, "E1", "2026-01-01", "2026-01-02")
    assert result == {
        "category": "SUCCESS", "start_date": "2026-01-01", "end_date": "2026-01-02",
        "status": [], "days": {}, "averages": {},
    }


@pytest.mark.asyncio
async def test_get_insights_summary_preserves_an_unrecognized_status_code():
    """A future GreytHR status code outside P/H/L/O must still come through
    (code + days intact) rather than being silently dropped -- only its
    human-readable label is unknown (None)."""
    client = FakeClient(insights_response={
        "startDate": "2026-01-01", "endDate": "2026-09-30",
        "status": [{"type": "X", "days": 2}], "days": [], "averages": [],
    })
    result = await attendance_query.get_insights_summary(client, "E1", "2026-01-01", "2026-09-30")
    assert result["status"] == [{"code": "X", "label": None, "days": 2}]


@pytest.mark.asyncio
async def test_get_insights_summary_never_swallows_a_greythr_server_error():
    """A genuine upstream failure must propagate as an exception, exactly
    like every other function in this module -- never rewritten into a
    fake empty summary."""
    from app.greythr.client import GreytHRError

    class _FailingInsightsClient(FakeClient):
        async def get(self, path, params=None):
            if "insights" in path:
                raise GreytHRError("server error 500: " + path)
            return await super().get(path, params)

    with pytest.raises(GreytHRError):
        await attendance_query.get_insights_summary(_FailingInsightsClient(), "E1", "2026-01-01", "2026-09-30")


@pytest.mark.asyncio
async def test_not_available_never_touches_greythr():
    client = FakeClient()
    result = await attendance_query.not_available(employee_no="E1")
    assert result["category"] == "NOT_AVAILABLE"
    assert client.calls == []


@pytest.mark.asyncio
async def test_not_authorized_never_touches_greythr():
    client = FakeClient()
    result = await attendance_query.not_authorized(employee_no="E1", request_id=1)
    assert result["category"] == "NOT_AUTHORIZED"
    assert client.calls == []
