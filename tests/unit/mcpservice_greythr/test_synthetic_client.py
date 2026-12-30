"""The synthetic database: greytHR's shapes, and data that agrees with itself."""
from datetime import date, timedelta

import pytest

from app.greythr import attendance_query, config, employee_query, leave_query, synthetic
from app.greythr.client import GreytHRNotFoundError, SyntheticHRClient
from libs import synthetic_org

YEAR = date.today().year
YEAR_RANGE = {"start": f"{YEAR}-01-01", "end": f"{YEAR}-12-31"}


@pytest.fixture(scope="module")
def path(tmp_path_factory):
    path = tmp_path_factory.mktemp("hr") / "hr.db"
    synthetic.build(path)
    return path


@pytest.fixture
def client(path):
    return SyntheticHRClient(path)


@pytest.mark.asyncio
async def test_list_paths_page_like_greythr(client):
    first = await client.get(config.EMPLOYEES_PATH, {"page": 0, "size": 50})
    last = await client.get(config.EMPLOYEES_PATH, {"page": 2, "size": 50})
    assert len(first["data"]) == 50 and first["pages"] == {"hasNext": True, "totalElements": 120}
    assert len(last["data"]) == 20 and last["pages"]["hasNext"] is False
    assert len(await client.get_paginated(config.EMPLOYEES_PATH)) == 120


@pytest.mark.asyncio
async def test_field_names_match_greythr(client):
    person = await client.get(config.EMPLOYEES_LOOKUP_PATH, {"q": "syn1010"})
    assert set(person) == {
        "employeeId", "employeeNo", "name", "designation", "email", "dateOfJoin", "gender", "dateOfBirth", "leftorg",
        "yearsInJob", "yearsInService", "relevantExperience", "prevExperience", "probationPeriod"}
    gid = person["employeeId"]
    balance = (await client.get(config.LEAVE_BALANCE_PATH.format(employee_id=gid, year=YEAR)))["list"]
    assert set(balance[0]) == {"leaveTypeCategory", "balance", "openingBalance", "grant", "availed", "applied",
                               "lapsed", "deducted", "encashed"}
    day = (await client.get(config.ATTENDANCE_MUSTER_PATH.format(employee_id=gid), YEAR_RANGE))["records"][0]
    assert set(day) == {"employee", "summary", "exceptions"}
    assert set(day["summary"]) == {"attendanceDate", "dayType", "shift", "firstInTime", "lastOutTime", "totalWorkHrs",
                                   "actualWorkHrs", "onLeave", "holidayAbsent", "absentReason"}
    tree = await client.get(config.EMPLOYEE_ORG_TREE_PATH.format(employee_id=gid))
    assert [e["level"] for e in tree] == [0, -1, -2][:len(tree)]
    assert set(tree[0]["manager"]) == {"employeeId", "employeeNo", "name"}


@pytest.mark.parametrize("url,params", [
    (config.EMPLOYEES_LOOKUP_PATH, {"q": "NOBODY1"}),
    (config.LEAVE_BALANCE_PATH.format(employee_id=99999, year=YEAR), None),
    ("/no/such/path", None),
])
@pytest.mark.asyncio
async def test_unknown_things_are_not_found(client, url, params):
    with pytest.raises(GreytHRNotFoundError):
        await client.get(url, params)


@pytest.mark.asyncio
async def test_balances_agree_with_leave_history_and_attendance(client):
    for person in synthetic_org.people()[::10]:
        balances = (await leave_query.get_balance(client, person.employee_no, YEAR))["balances"]
        history = (await leave_query.get_history(client, person.employee_no, f"{YEAR}-01-01", f"{YEAR}-12-31"))["history"]
        for balance in balances:
            used = sum(h["days"] for h in history if h["leave_type"] == balance["leave_type"] and h["status"] == "availed")
            assert balance["consumed"] == used and balance["available"] >= balance["pending"] >= 0
        so_far = await attendance_query.get_history(client, person.employee_no, f"{YEAR}-01-01", date.today().isoformat())
        summary = await attendance_query.get_insights_summary(client, person.employee_no, f"{YEAR}-01-01", f"{YEAR}-12-31")
        days = {s["label"]: s["days"] for s in summary["status"]}
        for label, status in (("present", "present"), ("leave", "on_leave"), ("absent", "absent")):
            assert days[label] == sum(r["status"] == status for r in so_far["records"])


@pytest.mark.asyncio
async def test_team_calendar_shows_leave_names_not_codes(client):
    everyone = [p.employee_no for p in synthetic_org.people()]
    calendar = await leave_query.get_bulk_leave_calendar(client, everyone, **{f"{k}_date": v for k, v in YEAR_RANGE.items()})
    names = {r["leave_type"] for e in calendar["entries"] for r in e["leave_records"]}
    assert names == {"Casual Leave", "Sick Leave", "Earned Leave"}


@pytest.mark.asyncio
async def test_profile_and_team_scope(client):
    employee, manager, hod, *_ = synthetic_org.demo_people()
    profile = (await employee_query.get_profile(client, employee.employee_no))["profile"]
    assert profile["department"] == employee.department
    assert profile["reporting_manager_id"] == manager.employee_no
    assert profile["skip_level_manager_id"] == hod.employee_no
    team = await employee_query.get_directory(client, manager_no=hod.employee_no)
    assert {manager.employee_no, employee.employee_no} & {e["employee_id"] for e in team["entries"]}
    assert {e["department"] for e in team["entries"]} == {hod.department}


def _dump(path, table):
    db = synthetic.connect(path)
    try:
        return [tuple(r) for r in db.execute(f"SELECT * FROM {table} ORDER BY 1, 2")]
    finally:
        db.close()


def test_new_days_are_added_without_rewriting_old_ones(tmp_path):
    path, then, now = tmp_path / "hr.db", date(2026, 12, 28), date(2027, 1, 5)
    synthetic.build(path, then)
    before = [r for r in _dump(path, "muster") if r[1] < then.isoformat()]
    synthetic.bring_up_to_date(path, now)
    after = _dump(path, "muster")

    assert [r for r in after if r[1] < then.isoformat()] == before
    assert any(r[1] == (now - timedelta(days=1)).isoformat() and r[7] for r in after)  # clocked in yesterday
    assert max(r[1] for r in after) == "2027-01-31"
    assert max(g[1] for g in _dump(path, "leave_grants")) == 2028
    synthetic.bring_up_to_date(path, now)
    assert _dump(path, "muster") == after


def test_generation_is_repeatable(tmp_path):
    for name in ("a.db", "b.db"):
        synthetic.build(tmp_path / name, date(2026, 6, 15))
    for table in ("employees", "leave_transactions", "muster"):
        assert _dump(tmp_path / "a.db", table) == _dump(tmp_path / "b.db", table)
