"""Answers questions straight from the data, with no LLM: "what is my leave balance" and "am I present today"
here, and calculations in instant.py."""
from __future__ import annotations

import logging
import re
from datetime import date
from typing import Optional

from app.agents.shared import instant

logger = logging.getLogger("agentservice.agents.quick_answers")

_FILLER = set("a are can check current currently display do for give have how i in is it kindly me my now of our please "
              "right see show status tell the this to today view what whats year you could want know am i'm".split())
_SELF = {"i", "my", "am", "i'm"}
_TYPES = {"casual": "Casual Leave", "sick": "Sick Leave", "earned": "Earned Leave"}
_BALANCE_WORDS = _FILLER | set(_TYPES) | set("leave leaves balance balances remaining left available many much days day".split())
_TODAY_WORDS = _FILLER | set("attendance present absent marked".split())


def words(message: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", message.lower().replace("’", "'").replace("what's", "whats"))


def _question(window: list[dict]) -> list[str]:
    return words(window[-1]["content"]) if window else []


def _days(value: float) -> str:
    return f"{value:g} day{'' if value == 1 else 's'}"


async def leave_balance(caller: dict, window: list[dict], token: Optional[str]) -> Optional[tuple[str, list[dict]]]:
    asked = set(_question(window))
    if not (asked <= _BALANCE_WORDS and asked & _SELF and asked & {"leave", "leaves"} and "today" not in asked
            and asked & {"balance", "balances", "remaining", "left", "available", "many", "much"}):
        return None
    from app.agents.leave.tool_calling_tools import get_leave_balance

    year = date.today().year
    result = await get_leave_balance(caller=caller, token=token, year=year)
    balances = result.get("balances")
    if result.get("error") or not balances:
        return None
    wanted = {_TYPES[t] for t in asked & set(_TYPES)}
    shown = [b for b in balances if not wanted or b["leave_type"] in wanted]
    if not shown:
        return None
    lines = [f"You have **{_days(sum(b['available'] for b in shown))}** of "
             f"{' and '.join(sorted(wanted)).lower() if wanted else 'leave'} available for {year}.", "",
             "| Leave type | Granted | Used | Pending approval | Available |", "| --- | --- | --- | --- | --- |"]
    lines += [f"| {b['leave_type']} | {b['granted']:g} | {b['consumed']:g} | {b['pending']:g} | {b['available']:g} |"
              for b in shown]
    return "\n".join(lines), [{"tool": "get_leave_balance", "arguments": {"year": year}, "result": result}]


_STATUS_TEXT = {
    "present": "You are marked **present** today", "absent": "You are marked **absent** today: no check-in is recorded yet",
    "on_leave": "You are **on leave** today", "holiday": "Today is a **holiday**", "weekend": "Today is a **weekend** day off",
}


async def attendance_today(caller: dict, window: list[dict], token: Optional[str]) -> Optional[tuple[str, list[dict]]]:
    asked = set(_question(window))
    if not (asked <= _TODAY_WORDS and asked & _SELF and "today" in asked and "year" not in asked
            and asked & {"attendance", "present", "absent"}):
        return None
    from app.agents.attendance.tool_calling_tools import get_daily_attendance

    today = date.today().isoformat()
    result = await get_daily_attendance(caller=caller, token=token, date=today)
    record = result.get("record") or {}
    text = _STATUS_TEXT.get(record.get("status"))
    if result.get("error") or text is None:
        return None
    if record.get("check_in"):
        text += f", with check-in at {record['check_in'][11:16]}"
        text += f" and check-out at {record['check_out'][11:16]}" if record.get("check_out") else ""
    return f"{text}.", [{"tool": "get_daily_attendance", "arguments": {"date": today}, "result": result}]


async def quick_answer(caller: dict, window: list[dict], token: Optional[str]) -> Optional[tuple[str, list[dict]]]:
    """An answer without the LLM, or None to use the normal path."""
    if not window:
        return None
    try:
        for attempt in (leave_balance, attendance_today):
            found = await attempt(caller, window, token)
            if found is not None:
                return found
        return await instant.answer(caller, window[-1]["content"], token)
    except Exception:
        logger.warning("quick answer failed; using the LLM", exc_info=True)
        return None
