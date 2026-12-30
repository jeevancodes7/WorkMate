"""leave_query.py -- GreytHR-backed leave engine, GET-only phase 1.
FakeClient stands in for GreytHRClient; roster resolution reuses the same
paginated-fetch mechanics as employee_query (via identity.resolve_gid)."""
import pytest

from app.greythr import config as greythr_config
from app.greythr import leave_query
from libs.resilience.single_flight import SingleFlight

ROSTER = [
    {
        "employeeId": 1, "employeeNo": "E1", "name": "Alice", "designation": "Eng", "email": "a@x.com",
        "dateOfJoin": "2020-01-01", "gender": "F", "dateOfBirth": "1990-01-01", "leftorg": False,
        "yearsInJob": None, "yearsInService": None, "relevantExperience": None, "prevExperience": None,
        "probationPeriod": 90,
    },
]


class FakeClient:
    def __init__(self, balance_response=None, transactions_response=None):
        self.balance_response = balance_response or {"list": []}
        self.transactions_response = transactions_response or {"list": []}
        self.calls = []
        self.single_flight = SingleFlight()

    async def get(self, path, params=None):
        self.calls.append((path, params))
        if path == greythr_config.EMPLOYEES_PATH:
            page, size = params["page"], params["size"]
            chunk = ROSTER[page * size:(page + 1) * size]
            return {"data": chunk, "pages": {"hasNext": (page + 1) * size < len(ROSTER)}}
        if "balance" in path:
            return self.balance_response
        if "transactions" in path:
            return self.transactions_response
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
async def test_get_balance_maps_fields_correctly():
    client = FakeClient(balance_response={"list": [
        {"leaveTypeCategory": "Casual Leave", "balance": 5.0, "grant": 12.0, "availed": 7.0, "applied": 2.0},
    ]})
    result = await leave_query.get_balance(client, "E1", 2026)
    assert result["category"] == "SUCCESS"
    assert result["balances"] == [
        {
            "leave_type": "Casual Leave", "year": 2026, "granted": 12.0, "consumed": 7.0,
            "available": 5.0, "pending": 2.0,
        },
    ]


@pytest.mark.asyncio
async def test_get_balance_guards_against_a_negative_availed_value(caplog):
    """Confirmed 2026-09-18: _transaction_record's sibling `days` field already needed an abs() guard because
    GreytHR can return negative raw values there -- `consumed`."""
    client = FakeClient(balance_response={"list": [
        {"leaveTypeCategory": "Casual Leave", "balance": 5.0, "grant": 12.0, "availed": -7.0, "applied": 0},
    ]})
    with caplog.at_level("WARNING"):
        result = await leave_query.get_balance(client, "E1", 2026)
    assert result["balances"][0]["consumed"] == 7.0
    assert any("negative" in record.message.lower() for record in caplog.records)


@pytest.mark.asyncio
async def test_get_balance_not_found_for_unknown_employee():
    client = FakeClient()
    result = await leave_query.get_balance(client, "NOPE", 2026)
    assert result["category"] == "NOT_FOUND"
    assert result["balances"] == []


@pytest.mark.asyncio
async def test_get_leave_types_maps_leave_type_names_only(caplog):
    """get_leave_types reuses get_balance's own confirmed-live call -- same FakeClient, same balance_response
    fixture -- and returns ONLY the leave_type name per entry, never granted/consumed/available/pending."""
    client = FakeClient(balance_response={"list": [
        {"leaveTypeCategory": "Casual Leave", "balance": 5.0, "grant": 12.0, "availed": 7.0, "applied": 2.0},
        {"leaveTypeCategory": "Sick Leave", "balance": 3.0, "grant": 6.0, "availed": 3.0, "applied": 0.0},
    ]})
    result = await leave_query.get_leave_types(client, "E1", 2026)
    assert result["category"] == "SUCCESS"
    assert result["leave_types"] == [{"leave_type": "Casual Leave"}, {"leave_type": "Sick Leave"}]
    for entry in result["leave_types"]:
        assert "granted" not in entry
        assert "consumed" not in entry
        assert "available" not in entry
        assert "pending" not in entry


@pytest.mark.asyncio
async def test_get_leave_types_does_not_hard_code_any_leave_type_name():
    """No fixed/guessed leave-type list exists anywhere in this function."""
    client = FakeClient(balance_response={"list": [
        {"leaveTypeCategory": "Compassionate Leave", "balance": 2.0, "grant": 2.0, "availed": 0.0, "applied": 0.0},
    ]})
    result = await leave_query.get_leave_types(client, "E1", 2026)
    assert result["leave_types"] == [{"leave_type": "Compassionate Leave"}]


@pytest.mark.asyncio
async def test_get_leave_types_empty_balance_is_a_genuine_success_not_an_error():
    """A real GreytHR response with zero configured leave types must stay
    an honest SUCCESS with an empty list -- never conflated with a
    retrieval failure."""
    client = FakeClient(balance_response={"list": []})
    result = await leave_query.get_leave_types(client, "E1", 2026)
    assert result == {"category": "SUCCESS", "leave_types": []}


@pytest.mark.asyncio
async def test_get_leave_types_not_found_for_unknown_employee():
    """Same NOT_FOUND path as get_balance (reused directly, not
    reimplemented) -- confirms the error is distinguishable from a genuine
    empty-but-successful result."""
    client = FakeClient()
    result = await leave_query.get_leave_types(client, "NOPE", 2026)
    assert result["category"] == "NOT_FOUND"
    assert result["leave_types"] == []
    assert "error" in result


@pytest.mark.asyncio
async def test_get_leave_types_never_swallows_a_greythr_server_error():
    """A genuine upstream failure (5xx/429/timeout/malformed) must never be rewritten into a fake 'no leave
    types found'."""
    from app.greythr.client import GreytHRError

    class _FailingBalanceClient(FakeClient):
        """Roster resolution (resolve_gid -> fetch_roster) must succeed
        normally -- only the balance call itself fails, isolating the
        failure to the exact call get_leave_types reuses from get_balance."""
        async def get(self, path, params=None):
            if "balance" in path:
                raise GreytHRError("server error 500: " + path)
            return await super().get(path, params)

    with pytest.raises(GreytHRError):
        await leave_query.get_leave_types(_FailingBalanceClient(), "E1", 2026)


@pytest.mark.asyncio
async def test_get_history_maps_fields_and_defaults_date_range():
    client = FakeClient(transactions_response={"list": [
        {
            "leaveTypeCategory": {"description": "Sick Leave"}, "fromDate": "2026-03-05", "toDate": "2026-03-06",
            "days": -2, "cancelled": False, "reason": "flu",
            "leaveTransactionType": {"id": 3, "description": "Availed"},
        },
    ]})
    result = await leave_query.get_history(client, "E1")
    assert result["category"] == "SUCCESS"
    assert result["history"] == [{
        "leave_type": "Sick Leave", "start_date": "2026-03-05", "end_date": "2026-03-06",
        "status": "availed", "days": 2, "reason": "flu",
    }]
    transactions_call = next(c for c in client.calls if "transactions" in c[0])
    assert "start" in transactions_call[1] and "end" in transactions_call[1]


@pytest.mark.asyncio
async def test_cancelled_transaction_maps_to_cancelled_status():
    client = FakeClient(transactions_response={"list": [
        {
            "leaveTypeCategory": {"description": "Casual Leave"}, "fromDate": "2026-01-01", "toDate": "2026-01-01",
            "days": -1, "cancelled": True, "reason": "",
            "leaveTransactionType": {"id": 3, "description": "Availed"},
        },
    ]})
    result = await leave_query.get_history(client, "E1")
    assert result["history"][0]["status"] == "cancelled"


@pytest.mark.asyncio
async def test_cancelled_takes_priority_over_leave_transaction_type():
    """cancelled must win even if leaveTransactionType still says "Availed"
    -- same precedence this code already had before this fix, unchanged."""
    client = FakeClient(transactions_response={"list": [
        {
            "leaveTypeCategory": {"description": "Casual Leave"}, "fromDate": "2026-01-01", "toDate": "2026-01-01",
            "days": -1, "cancelled": True, "reason": "",
            "leaveTransactionType": {"id": 3, "description": "Availed"},
        },
    ]})
    result = await leave_query.get_history(client, "E1")
    assert result["history"][0]["status"] == "cancelled"


@pytest.mark.asyncio
async def test_pending_transaction_is_not_reported_as_availed():
    """Confirmed live 2026-09-18 against WMI464's real leave history."""
    client = FakeClient(transactions_response={"list": [
        {
            "leaveTypeCategory": {"description": "Casual Leave"}, "fromDate": "2026-05-01", "toDate": "2026-05-01",
            "days": -1, "cancelled": False, "reason": "",
            "leaveTransactionType": {"id": 1, "description": "Applied"},
        },
    ]})
    result = await leave_query.get_history(client, "E1")
    assert result["history"][0]["status"] == "pending"


@pytest.mark.asyncio
async def test_missing_leave_transaction_type_defaults_to_pending_not_availed():
    """Same fix, defensive direction: if the field is ever absent entirely (e.g. an older/different GreytHR
    response shape), the safe default is "pending" (prompts a human to check), never the old, dangerous default
    of "availed"."""
    client = FakeClient(transactions_response={"list": [
        {
            "leaveTypeCategory": {"description": "Casual Leave"}, "fromDate": "2026-05-01", "toDate": "2026-05-01",
            "days": -1, "cancelled": False, "reason": "",
        },
    ]})
    result = await leave_query.get_history(client, "E1")
    assert result["history"][0]["status"] == "pending"


class _MultiEmployeeFakeClient:
    """Own FakeClient variant for get_bulk_leave_calendar -- backs the "All employees - Leave Transactions"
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
        if path == greythr_config.LEAVE_TRANSACTIONS_ALL_PATH:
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


@pytest.mark.asyncio
async def test_get_bulk_leave_calendar_aggregates_per_employee():
    """LIVE-VERIFIED 2026-09-15 shape (superseding an earlier, never- independently-confirmed assumption that
    turned out wrong -- see get_bulk_leave_calendar's own docstring)."""
    roster = [_roster_row(1, "E1"), _roster_row(2, "E2")]
    bulk_groups = [
        {"employeeId": 1, "list": [
            {"leaveTypeCategory": 2, "fromDate": "2026-03-05", "toDate": "2026-03-06",
             "days": -2, "cancelled": False, "reason": "trip"},
        ]},
        {"employeeId": 2, "list": [
            {"leaveTypeCategory": {"description": "Sick Leave"}, "fromDate": "2026-03-10", "toDate": "2026-03-10",
             "days": -1, "cancelled": False, "reason": "flu"},
        ]},
    ]
    client = _MultiEmployeeFakeClient(roster, bulk_groups)

    result = await leave_query.get_bulk_leave_calendar(client, ["E1", "E2"], "2026-03-01", "2026-03-31")

    assert result["category"] == "SUCCESS"
    by_employee = {e["employee_no"]: e["leave_records"] for e in result["entries"]}
    assert by_employee["E1"][0]["leave_type"] == "Sick Leave"  # code 2, translated
    assert by_employee["E2"][0]["leave_type"] == "Sick Leave"  # dict shape still supported
    calls = [c for c in client.calls if c[0] == greythr_config.LEAVE_TRANSACTIONS_ALL_PATH]
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_get_bulk_leave_calendar_follows_pagination_across_multiple_pages(monkeypatch):
    """LIVE-CONFIRMED 2026-09-15: this endpoint genuinely paginates (25 per page against the real tenant) -- a
    single, unpaginated client.get() call silently returned only page 1, dropping every employee on a later
    page."""
    monkeypatch.setattr(leave_query, "DEFAULT_PAGE_SIZE", 1)
    roster = [_roster_row(i, f"E{i}") for i in range(1, 4)]
    bulk_groups = [
        {"employeeId": i, "list": [
            {"leaveTypeCategory": 1, "fromDate": "2026-03-01", "toDate": "2026-03-01",
             "days": -1, "cancelled": False, "reason": f"reason{i}"},
        ]}
        for i in range(1, 4)
    ]
    client = _MultiEmployeeFakeClient(roster, bulk_groups)

    result = await leave_query.get_bulk_leave_calendar(client, ["E1", "E2", "E3"], "2026-03-01", "2026-03-31")

    by_employee = {e["employee_no"]: e["leave_records"] for e in result["entries"]}
    assert by_employee["E3"][0]["reason"] == "reason3"  # only reachable via page-following


@pytest.mark.asyncio
async def test_get_bulk_leave_calendar_empty_list_is_success_not_error():
    client = _MultiEmployeeFakeClient([], [])
    result = await leave_query.get_bulk_leave_calendar(client, [], "2026-03-01", "2026-03-31")
    assert result == {"category": "SUCCESS", "entries": []}
    assert client.calls == []


@pytest.mark.asyncio
async def test_get_bulk_leave_calendar_employee_with_no_transactions_gets_empty_records():
    roster = [_roster_row(1, "E1")]
    client = _MultiEmployeeFakeClient(roster, [])
    result = await leave_query.get_bulk_leave_calendar(client, ["E1"], "2026-03-01", "2026-03-31")
    assert result["entries"] == [{"employee_no": "E1", "leave_records": []}]


@pytest.mark.asyncio
async def test_not_available_never_touches_greythr():
    client = FakeClient()
    result = await leave_query.not_available(employee_no="E1")
    assert result["category"] == "NOT_AVAILABLE"
    assert client.calls == []
