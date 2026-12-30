"""Shared `employee_no` -> GreytHR numeric employeeId resolution, used by every GreytHR-backed domain module
outside employee_query.py."""
from typing import Optional

from app.greythr.client import SyntheticHRClient
from app.greythr.people import fetch_roster


async def resolve_gid(client: SyntheticHRClient, employee_no: str) -> Optional[int]:
    rows = await fetch_roster(client)
    needle = employee_no.strip().upper()
    row = next((r for r in rows if r["employee_id"].strip().upper() == needle), None)
    return row["_gid"] if row else None
