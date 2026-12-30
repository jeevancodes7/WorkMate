"""Employee tools: who is in scope, search, profile, reporting lines and headcount figures."""
from datetime import date, timedelta

import pytest

from app.greythr import config, employee_query, employee_stats, people
from app.greythr.client import GreytHRError, GreytHRNotFoundError
from libs.resilience.single_flight import SingleFlight


def _raw(gid, name, *, years=1.0, gender="M", left=False, designation="Engineer"):
    return {"employeeId": gid, "employeeNo": f"E{gid}", "name": name, "designation": designation,
            "email": f"e{gid}@example.com", "dateOfJoin": (date.today() - timedelta(days=int(years * 365.25))).isoformat(),
            "gender": gender, "dateOfBirth": "1990-05-14", "leftorg": left, "yearsInService": years}


ALICE = _raw(1, "Alice", years=8, gender="F")
BOB = _raw(2, "Bob")
CAROL = _raw(3, "Carol", years=4, gender="F", left=True, designation="Manager")
DAVE = _raw(4, "Dave")


class FakeClient:
    """greytHR-shaped answers for a tiny company: Alice manages Bob (and Carol, who has left)."""

    def __init__(self, roster=(ALICE, BOB, CAROL), departments=None, chains=None, broken=()):
        self.roster, self.broken, self.single_flight = list(roster), broken, SingleFlight()
        self.departments = departments or {1: "Engineering", 2: "Engineering", 3: "Sales"}
        self.chains = chains or {2: [1], 3: [1]}

    async def get_paginated(self, path, params=None, page_size=200):
        if path == config.EMPLOYEES_PATH:
            return self.roster
        if path == config.BULK_CATEGORIES_PATH:
            return [{"employeeId": gid, "categoryList": [
                {"category": 2, "value": 1, "categoryDesc": "Department", "valueDesc": name},
                {"category": 3, "value": 1, "categoryDesc": "Work Location", "valueDesc": "Pune"}]}
                for gid, name in self.departments.items()]
        return [{"employeeId": r["employeeId"], "orgtree": self.chains.get(r["employeeId"])} for r in self.roster]

    async def get(self, path, params=None):
        if any(path.endswith(b) for b in self.broken):
            raise GreytHRError("down")
        if path.endswith("/pf"):
            raise GreytHRNotFoundError(path)
        return [{"country": "US"}] if path.endswith("/visa") else [{"name": "Spouse"}]


@pytest.fixture
def client():
    return FakeClient()


def _ids(rows):
    return [r["employee_id"] for r in rows]


# --- Filters and totals -----------------------------------------------------

def test_all_filters_must_match_and_contains_ignores_case():
    rows = [{"name": "Ann Lee", "prev_experience": 5}, {"name": "Ann Roy", "prev_experience": 1}]
    assert people.apply_filters(rows, [{"field": "name", "operator": "contains", "value": "ANN"},
                                       {"field": "prev_experience", "operator": "gt", "value": "2"}]) == rows[:1]


def test_sorting_puts_the_largest_first_when_descending():
    assert people.apply_sort([{"x": 1}, {"x": 3}, {"x": 2}], {"field": "x", "direction": "desc"})[0] == {"x": 3}


def test_totals_skip_missing_values():
    rows = [{"d": "A", "x": 2}, {"d": "A", "x": 4}, {"d": "B", "x": None}]
    assert people.apply_aggregate(rows, "d", {"type": "count"}) == {"A": 2, "B": 1}
    assert people.apply_aggregate(rows, "d", {"type": "avg", "field": "x"}) == {"A": 3, "B": None}


def test_tenure_bands_and_gender_labels():
    assert [employee_stats.band(y) for y in (1.5, 3, 9.9, 10)] == ["0-2", "3-5", "6-10", "10+"]
    assert [employee_stats.gender_of(g) for g in ("M", "Female", None)] == ["male", "female", "unspecified"]


# --- Who is in scope (the access boundary) ----------------------------------

@pytest.mark.asyncio
async def test_people_who_left_are_hidden_unless_asked_for(client):
    assert _ids(await people.people_in_scope(client)) == ["E1", "E2"]
    left = [{"field": "employment_status", "operator": "eq", "value": "inactive"}]
    assert _ids(await people.people_in_scope(client, filters=left)) == ["E3"]


@pytest.mark.asyncio
async def test_a_managers_team_is_everyone_below_them_and_nobody_else():
    roster = [ALICE, BOB, DAVE, _raw(5, "Eve"), _raw(6, "Finn")]
    client = FakeClient(roster, {g: "Engineering" for g in (1, 2, 4, 5, 6)}, {2: [1], 4: [2, 1], 5: [1], 6: [5, 1]})
    assert _ids(await people.people_in_scope(client, manager_no=" e1 ")) == ["E2", "E4", "E5", "E6"]
    assert _ids(await people.people_in_scope(client, manager_no="E2")) == ["E4"]  # not Finn, under a sibling manager
    assert await people.people_in_scope(client, manager_no="E4") == []  # same department, but manages nobody
    assert await people.people_in_scope(client, manager_no="NOBODY") == []


@pytest.mark.asyncio
async def test_a_team_follows_reporting_lines_across_departments():
    client = FakeClient([ALICE, BOB, DAVE], {1: "Engineering", 2: "Sales", 4: "Engineering"}, {2: [1]})
    assert _ids(await people.people_in_scope(client, manager_no="E1")) == ["E2"]
    assert await people.people_in_scope(client, manager_no="E1", department="Engineering") == []


@pytest.mark.asyncio
async def test_filters_can_narrow_the_boundary_but_never_widen_it(client):
    wider = [{"field": "department", "operator": "in", "value": ["Engineering", "Sales"]}]
    assert _ids(await people.people_in_scope(client, manager_no="E1", filters=wider)) == ["E2"]


# --- Lists ------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_directory_is_never_cut_short_but_a_query_is():
    roster = [_raw(g, f"P{g}") for g in range(1, 81)]
    client = FakeClient(roster, {g: "Engineering" for g in range(1, 81)}, {2: [1]})
    directory = await employee_query.get_directory(client)
    assert len(directory["entries"]) == directory["total_count"] == 80
    query = await employee_query.run_query(client, limit=500)
    assert (len(query["results"]), query["total_matched"], query["truncated"]) == (50, 80, True)
    assert (await employee_query.run_query(client, aggregate={"type": "count"}))["aggregate"] == 80


@pytest.mark.asyncio
async def test_rows_show_managers_only_when_they_matter_and_no_internal_fields(client):
    plain = (await employee_query.get_directory(client, department="engineering"))["entries"][1]
    assert plain["department"] == "Engineering" and "manager_name" not in plain
    assert not any(k.startswith("_") for k in plain) and "tenure_years" not in plain
    assert (await employee_query.get_directory(client, manager_no="E1"))["entries"][0]["manager_name"] == "Alice"


# --- Search -----------------------------------------------------------------

async def _search(client, **wanted):
    return _ids((await employee_query.search(client, **wanted))["results"])


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["Kavita Rao", "kavita rao", "  Kavita   Rao "])
async def test_an_exact_name_wins_over_similar_ones(name):
    assert await _search(FakeClient([_raw(1, "Kavita Rao"), _raw(2, "Kavita Raok"), _raw(4, "Kavitha Rao")]), name=name) == ["E1"]


@pytest.mark.asyncio
async def test_partial_names_then_typos_then_nothing():
    client = FakeClient([_raw(1, "Rahul Das"), _raw(2, "Rahul Sen"), _raw(4, "Kavitha R")])
    assert await _search(client, name="rahul") == ["E1", "E2"]
    assert await _search(client, name="kavita r") == ["E4"]
    assert await _search(client, name="Completely Different") == []


@pytest.mark.asyncio
async def test_equally_similar_names_are_all_returned():
    assert await _search(FakeClient([_raw(1, "Ravi Kumar"), _raw(2, "Ravi Kumaz")]), name="Ravi Kumal") == ["E1", "E2"]


@pytest.mark.asyncio
async def test_search_filters_and_exact_number(client):
    assert await _search(client, department="engin") == ["E1", "E2"]
    assert await _search(client, reporting_manager=" e1 ") == ["E2"]
    assert await _search(client, work_location="pune", name="bob") == ["E2"]
    assert await _search(client, employee_no="e3") == ["E3"]  # found by number even after leaving
    assert await _search(client, employee_no="NOPE") == []


# --- One person and reporting lines -----------------------------------------

@pytest.mark.asyncio
async def test_a_profile_has_the_manager_and_the_persons_own_records(client):
    profile = (await employee_query.get_profile(client, "e2"))["profile"]
    assert (profile["department"], profile["birthday"]) == ("Engineering", "05-14")
    assert (profile["reporting_manager_id"], profile["manager_name"], profile["manager_email"]) == ("E1", "Alice", "e1@example.com")
    assert profile["pf_esi"] is None and profile["visa_details"] and profile["family_members"]
    assert (await employee_query.get_profile(client, "E99"))["profile"] is None


@pytest.mark.asyncio
async def test_a_profile_survives_one_missing_record():
    profile = (await employee_query.get_profile(FakeClient(broken=("/families",)), "E1"))["profile"]
    assert profile["family_members"] == [] and profile["visa_details"]


@pytest.mark.asyncio
async def test_hierarchy_lists_managers_upward_and_active_direct_reports():
    client = FakeClient([ALICE, BOB, CAROL, DAVE], chains={2: [1], 3: [1], 4: [2, 1]})
    found = await employee_query.get_hierarchy(client, "E4")
    assert found["manager_chain"] == ["E2", "E1"] == [m["employee_id"] for m in found["manager_chain_entries"]]
    assert found["manager_chain_entries"][0] == {"employee_id": "E2", "name": "Bob", "designation": "Engineer", "manager_id": "E1"}
    assert _ids((await employee_query.get_hierarchy(client, "E1"))["direct_reports"]) == ["E2"]


@pytest.mark.asyncio
async def test_an_unknown_person_gives_an_access_check_nothing_to_allow(client):
    found = (await employee_query.get_bulk_hierarchy_context(client, ["E2", "NOPE"]))["results"]
    assert (found["E2"]["target_department"], found["E2"]["manager_chain"]) == ("Engineering", ["E1"])
    assert (found["NOPE"]["target_department"], found["NOPE"]["manager_chain"]) == (None, [])
    assert (await employee_query.get_hierarchy(client, "NOPE"))["direct_reports"] == []


@pytest.mark.asyncio
async def test_management_status_counts_only_active_reports(client):
    status = (await employee_query.get_management_status(client, ["E1", "E2"]))["results"]
    assert status == {"E1": {"is_manager": True, "direct_report_count": 1}, "E2": {"is_manager": False, "direct_report_count": 0}}
    assert (await employee_query.list_managers(client))["managers"] == [
        {"employee_id": "E1", "name": "Alice", "direct_report_count": 1}]


# --- Figures ----------------------------------------------------------------

@pytest.mark.asyncio
async def test_headcounts_and_tenure(client):
    assert (await employee_stats.count(client))["count"] == 2
    assert (await employee_stats.count(client, has_manager=False))["count"] == 1
    assert (await employee_stats.count(client, min_tenure_years=3))["count"] == 1
    tenure = await employee_stats.average_tenure(client, department="Engineering")
    assert tenure["headcount"] == 2 and tenure["average_years"] == pytest.approx(4.5, abs=0.02)
    assert (await employee_stats.average_tenure(client, department="Nope"))["average_years"] is None
    assert (await employee_stats.tenure_distribution(client))["buckets"] == {"0-2": 1, "3-5": 0, "6-10": 1, "10+": 0}


@pytest.mark.asyncio
async def test_figures_per_department_leave_out_people_who_left(client):
    assert (await employee_stats.list_departments(client))["departments"] == [{"name": "Engineering", "headcount": 2}]
    assert (await employee_stats.department_gender_distribution(client))["departments"] == {
        "Engineering": {"male": 1, "female": 1, "unspecified": 0}}
