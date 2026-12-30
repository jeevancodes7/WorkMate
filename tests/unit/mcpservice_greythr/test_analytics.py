"""analytics.py against figures worked out separately, in plain SQL."""
from datetime import date, timedelta

import pytest

from app.greythr import synthetic
from app.greythr.analytics import InvalidRequest, analyze
from libs import synthetic_org

YEAR = date.today().year
TODAY = date.today().isoformat()
ALL = {"everyone": True}
WORKING = {"field": "status", "operator": "in", "value": ["present", "absent", "on_leave"]}
PRESENT = {"field": "status", "value": "present"}


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    path = tmp_path_factory.mktemp("hr") / "hr.db"
    synthetic.build(path)
    connection = synthetic.connect(path)
    yield connection
    connection.close()


def _one(db, sql, *params):
    return db.execute(sql, params).fetchone()[0]


def test_attendance_percentage_and_probability(db):
    present = _one(db, "SELECT COUNT(*) FROM muster m JOIN employees e USING (employeeId) WHERE leftorg = 0 AND onLeave = 0 "
                       "AND firstInTime IS NOT NULL AND attendanceDate BETWEEN ? AND ?", f"{YEAR}-01-01", TODAY)
    working = _one(db, "SELECT COUNT(*) FROM muster m JOIN employees e USING (employeeId) WHERE leftorg = 0 AND dayType = 'Regular' "
                       "AND holidayAbsent = 0 AND attendanceDate BETWEEN ? AND ?", f"{YEAR}-01-01", TODAY)
    result = analyze(db, scope=ALL, dataset="attendance", filters=[WORKING],
                     metrics=[{"type": "rate", "name": "attendance", "filters": [PRESENT]}])
    assert result["overall"]["attendance"] == {
        "matching": present, "out_of": working, "percent": pytest.approx(present / working * 100, abs=0.01),
        "probability": round(present / working, 4)}


def test_ranking_people_by_leave_both_ways(db):
    expected = {r[0]: r[1] for r in db.execute(
        "SELECT employeeNo, COALESCE(SUM(-days), 0) FROM employees e LEFT JOIN leave_transactions t ON t.employeeId = e.employeeId "
        "AND cancelled = 0 AND fromDate BETWEEN ? AND ? WHERE leftorg = 0 GROUP BY 1", (f"{YEAR}-01-01", f"{YEAR}-12-31"))}
    for direction in ("asc", "desc"):
        result = analyze(db, scope=ALL, dataset="leave", group_by=["employee_no"], metrics=[{"type": "sum", "field": "days"}],
                         sort={"by": "sum_days", "direction": direction}, limit=200)
        assert {g["employee_no"]: g["sum_days"] for g in result["groups"]} == expected
        values = [g["sum_days"] for g in result["groups"]]
        assert values == sorted(values, reverse=direction == "desc")
        assert [g["rank"] for g in result["groups"]] == [1 + sum(v > x if direction == "desc" else v < x for v in values) for x in values]


def test_totals_shares_averages_and_having_agree(db):
    result = analyze(db, scope=ALL, dataset="leave", group_by=["department"], metrics=[
        {"type": "sum", "field": "days", "name": "days"}, {"type": "count", "name": "requests"},
        {"type": "avg", "field": "days", "name": "typical"}, {"type": "sum_per_person", "field": "days", "name": "each"},
        {"type": "share_of_total", "field": "days", "name": "share"}, {"type": "people", "name": "takers"},
        {"type": "people_rate", "name": "sick", "filters": [{"field": "leave_type", "value": "sick"}]}])
    groups = result["groups"]
    assert sum(g["days"] for g in groups) == result["overall"]["days"]
    assert sum(g["share"]["percent"] for g in groups) == pytest.approx(100, abs=0.1)
    headcount = {}
    for p in db.execute("SELECT employeeNo FROM employees WHERE leftorg = 0"):
        department = synthetic_org.by_employee_no()[p[0]].department
        headcount[department] = headcount.get(department, 0) + 1
    for g in groups:
        assert g["typical"] == pytest.approx(g["days"] / g["requests"], abs=0.01)
        assert g["each"] == pytest.approx(g["days"] / headcount[g["department"]], abs=0.01)
        assert g["sick"]["out_of"] == headcount[g["department"]] >= g["takers"] >= g["sick"]["matching"]
    limit = sorted(g["days"] for g in groups)[3]
    kept = analyze(db, scope=ALL, dataset="leave", group_by=["department"], metrics=[{"type": "sum", "field": "days", "name": "days"}],
                   having=[{"metric": "days", "operator": "gte", "value": limit}])
    assert kept["group_count"] == sum(g["days"] >= limit for g in groups)


def test_median_spread_times_and_months(db):
    result = analyze(db, scope=ALL, dataset="attendance", group_by=["month"], metrics=[
        {"type": "median", "field": "work_hours"}, {"type": "stdev", "field": "work_hours"},
        {"type": "avg", "field": "check_in"}, {"type": "min", "field": "check_in"}])
    months = [g["month"] for g in result["groups"]]
    assert months == [f"{YEAR}-{m:02d}" for m in range(1, date.today().month + 1)]
    assert all(g["min_check_in"] < g["avg_check_in"] < "10:00" and "rank" not in g for g in result["groups"])


def test_weekdays_are_in_week_order(db):
    result = analyze(db, scope=ALL, dataset="attendance", filters=[WORKING], group_by=["weekday"], start_date=f"{YEAR - 1}-01-01")
    assert [g["weekday"] for g in result["groups"]] == ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]


def test_balances_match_the_leave_tool(db):
    from app.greythr.client import _balance  # the tool people see balances through

    for gid, number in list(db.execute("SELECT employeeId, employeeNo FROM employees WHERE leftorg = 0"))[::9]:
        official = _balance(db, {}, employee_id=gid, year=YEAR)["list"]
        result = analyze(db, scope={"employee_no": number}, dataset="leave_balance", metrics=[{"type": "sum", "field": "available"}])
        assert result["overall"]["sum_available"] == sum(b["balance"] for b in official)


def test_scope_is_a_hard_boundary(db):
    _, manager, hod, *_ = synthetic_org.demo_people()
    people = synthetic_org.by_employee_no()

    def reports_to(person, boss):
        while person.manager_no:
            if person.manager_no == boss:
                return True
            person = people[person.manager_no]
        return False

    current = {r[0] for r in db.execute("SELECT employeeNo FROM employees WHERE leftorg = 0")}
    for boss in (manager, hod):
        for dataset in ("employees", "attendance", "leave", "leave_balance"):
            rows = analyze(db, scope={"manager_no": boss.employee_no}, dataset=dataset, group_by=["employee_no"], limit=200)["groups"]
            assert {r["employee_no"] for r in rows} == {n for n in current if reports_to(people[n], boss.employee_no)}
    outsider = analyze(db, scope={"manager_no": manager.employee_no}, dataset="leave",
                       filters=[{"field": "employee_no", "value": hod.employee_no}])
    assert outsider["rows_matched"] == 0 and outsider["people_in_scope"] == 0
    with pytest.raises(InvalidRequest):
        analyze(db, scope={}, dataset="leave")


def test_ties_cut_off_by_the_limit_are_reported(db):
    result = analyze(db, scope=ALL, dataset="attendance", start_date=TODAY, group_by=["employee_no"], limit=1)
    assert result["also_tied_with_last_shown"] == result["group_count"] - 1 > 0


def test_listing_records(db):
    result = analyze(db, scope=ALL, dataset="employees", fields=["name", "tenure_years"], limit=5,
                     sort={"by": "tenure_years", "direction": "desc"})
    years = [r["tenure_years"] for r in result["rows"]]
    assert years == sorted(years, reverse=True) and len(years) == 5 and result["more_rows_not_shown"] > 0
    leave = analyze(db, scope=ALL, dataset="leave", limit=200)["rows"]
    assert "reason" not in leave[0] and all(r["status"] != "cancelled" for r in leave)


@pytest.mark.parametrize("request_,message", [
    ({"dataset": "salaries"}, "dataset must be"),
    ({"dataset": "leave", "metrics": [{"type": "sum", "field": "reason"}]}, "no field 'reason'"),
    ({"dataset": "leave", "metrics": [{"type": "sum", "field": "name"}]}, "needs a number field"),
    ({"dataset": "leave", "metrics": [{"type": "rate"}]}, "needs its own filters"),
    ({"dataset": "leave", "filters": [{"field": "department", "value": "Legal"}]}, "Values:"),
    ({"dataset": "leave", "filters": [{"field": "leave_type", "value": "leave"}]}, "Values:"),
    ({"dataset": "leave", "start_date": "last month"}, "YYYY-MM-DD"),
    ({"dataset": "attendance", "start_date": (date.today() + timedelta(days=5)).isoformat(),
      "end_date": (date.today() + timedelta(days=9)).isoformat()}, "future"),
    ({"dataset": "leave", "group_by": ["month"], "sort": {"by": "nothing"}}, "sort by one of"),
    ({"dataset": "leave", "filters": [{"field": "name'; DROP TABLE employees;--", "value": 1}]}, "no field"),
])
def test_a_bad_request_explains_itself(db, request_, message):
    with pytest.raises(InvalidRequest, match=message.replace("(", r"\(")):
        analyze(db, scope=ALL, **request_)


def test_counting_a_field_never_adds_it_up(db):
    metrics = [{"type": "count"}, {"type": "count", "field": "days", "name": "with_days"},
               {"type": "count", "field": "employee_no", "name": "records"}, {"type": "people", "name": "p"},
               {"type": "sum", "field": "days"}]
    found = analyze(db, scope=ALL, dataset="leave", metrics=metrics)["overall"]
    assert found["with_days"] == found["count"] != found["sum_days"]
    assert found["people"] == found["p"] < found["count"] and "records" not in found
    late = analyze(db, scope=ALL, dataset="attendance", metrics=[
        {"type": "count", "field": "late", "name": "a"},
        {"type": "count", "name": "b", "filters": [{"field": "late", "operator": "eq", "value": True}]}])["overall"]
    assert late["a"] == late["b"] > 0
