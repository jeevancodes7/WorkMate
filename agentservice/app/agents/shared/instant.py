"""Answers common HR questions in milliseconds, with no LLM."""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Optional

from app.agents.shared.analysis import analyze_hr_data

_FILLER = set("""a all am an and are as at been by current currently days day did display do does employee
employees find for from get give had has have i in is it kindly list many me my name number of on or our out over per
please records record see show so staff status tell the their there this to total up us was were what whats when which
who whos will with you your people person persons everyone wise each every""".split()) - {"will", "their", "or"}
_MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
_DAYS = [d.lower() for d in calendar.day_name]
_GROUPS = {"department": "department", "designation": "designation", "role": "designation", "location": "location",
           "gender": "gender", "month": "month", "weekday": "weekday", "leave type": "leave_type"}
_GROUP = "|".join(_GROUPS)
_WORKING_DAY = {"field": "status", "operator": "in", "value": ["present", "absent", "on_leave"]}
_MATCH = {s: [{"field": "status", "value": s}] for s in ("present", "absent", "on_leave")}
_MATCH["late"] = [{"field": "late", "value": True}]
_SAID = {"present": "present", "absent": "absent", "on_leave": "on leave", "late": "late"}
_LIST_LIMIT = 50


@dataclass
class Question:
    kind: str
    topic: str
    scope: Optional[str] = None  # me, team, company; None = decided by who is asking
    start: Optional[date] = None
    end: Optional[date] = None
    period: str = "this year"
    status: Optional[str] = None
    group: Optional[str] = None
    direction: str = "desc"
    limit: int = _LIST_LIMIT
    filters: list[dict] = field(default_factory=list)
    leave_type: Optional[str] = None
    weekday: Optional[str] = None


class _Text:
    """The question, shrinking as its phrases are recognised."""

    def __init__(self, message: str) -> None:
        text = message.lower().replace("’", "'").replace("organisation", "organization")
        text = re.sub(r"\b(what|who)'s\b", r"\1 is", text).replace("i'm", "i am").replace("%", " percent ")
        self.left = " " + " ".join(re.findall(r"[a-z0-9']+", text)) + " "
        self.take("(?:can|could|would) you|can i (?:see|know|get)|i want to (?:see|know)")  # politeness; any other "can" isn't ours

    def take(self, pattern: str) -> Optional[re.Match]:
        found = re.search(rf"(?<= )(?:{pattern})(?= )", self.left)
        if found:
            self.left = f"{self.left[:found.start()]} {self.left[found.end():]}"
            self.left = re.sub(r" +", " ", self.left)
        return found


def _take_period(text: _Text, today: date) -> Optional[tuple[date, date, str]]:
    if text.take("today|now|right now"):
        return today, today, "today"
    if text.take("yesterday"):
        return today - timedelta(1), today - timedelta(1), "yesterday"
    if text.take("tomorrow"):
        return today + timedelta(1), today + timedelta(1), "tomorrow"
    found = text.take(r"(this|current|last|previous|next) (week|month|quarter|year)(?: so far)?")
    if found:
        which, unit = found[1], found[2]
        step = {"this": 0, "current": 0, "next": 1}.get(which, -1)
        name = f"{ {0: 'this', 1: 'next', -1: 'last'}[step]} {unit}"
        if unit == "week":
            start = today - timedelta(today.weekday()) + timedelta(7 * step)
            return start, start + timedelta(6), name
        size = {"month": 1, "quarter": 3, "year": 12}[unit]
        index = (today.year * 12 + today.month - 1) // size + step
        first, after = index * size, (index + 1) * size
        return (date(first // 12, first % 12 + 1, 1), date(after // 12, after % 12 + 1, 1) - timedelta(1), name)
    found = text.take(rf"(?:in |for |during )?({'|'.join(_MONTHS)})(?: (20\d\d))?")
    if found:
        month, year = _MONTHS[found[1]], int(found[2] or today.year)
        return (date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1]), f"{found[1].title()} {year}")
    found = text.take(r"(?:in |for |during )?(20\d\d)")
    if found:
        return date(int(found[1]), 1, 1), date(int(found[1]), 12, 31), found[1]
    return None


def _take_scope(text: _Text) -> Optional[str]:
    if text.take(r"(?:in |on |of |for |from |across |within )?(?:my|our) (?:whole |entire )?(?:team|teams|team's|team members)"):
        return "team"
    if text.take(r"(?:in |of |for |from |across |within )?my department"):
        return "department"
    if text.take(r"(?:in |of |for |from |across |within )?(?:the |our |whole |entire )*(?:company|organization)(?: wide)?"):
        return "company"
    if re.search(r" (my|i|me|mine) ", text.left) and not re.search(r" (show|give|tell|list) me ", text.left.replace(" my ", " ")):
        return "me"
    return "me" if re.search(r" (my|i|mine) ", text.left) else None


def _take_status(text: _Text) -> Optional[str]:
    for status, pattern in (("on_leave", "(?:be |being )?on leave"),
                            ("absent", "(?:be |being )?absent|absences|absence|absenteeism|absentees"),
                            ("late", "(?:be |being |come |came |coming |arrived |arriving )?late|latecomers|late comers|late arrivals"),
                            ("present", "(?:be |being )?present")):
        if text.take(pattern):
            return status
    return None


def read_question(message: str, today: Optional[date] = None) -> Optional[Question]:
    """What is being asked, or None if any part of it isn't understood."""
    today = today or date.today()
    text = _Text(message)
    if text.take(r"(?:who|what) is my (?:reporting |direct |line )?manager(?:'s name)?|who do i report to|my (?:reporting )?manager"):
        return Question("manager", "employee_information") if _only_filler(text) else None
    if text.take(r"my (?:own )?(?:employee |hr )?(?:profile|details)"):
        return Question("profile", "employee_information") if _only_filler(text) else None
    if text.take(r"my direct reports|who reports to me|who report to me|my reportees"):
        return Question("reports", "employee_information") if _only_filler(text) else None

    period = _take_period(text, today)
    scope = _take_scope(text)
    q = Question("", "", scope=scope)
    if period:
        q.start, q.end, q.period = period
    ordered = False
    if text.take(r"(?:in |by )?(?:descending|desc)(?: order)?|(?:highest|most|largest) first|high(?:est)? to low(?:est)?"):
        ordered = True
    elif text.take(r"(?:in |by )?(?:ascending|asc)(?: order)?|(?:lowest|least|fewest|smallest) first|low(?:est)? to high(?:est)?"):
        ordered, q.direction = True, "asc"
    found = text.take(r"(top|bottom)(?: (\d{1,2}))?")
    if found:
        ordered, q.limit, q.direction = True, int(found[2] or 5), "desc" if found[1] == "top" else "asc"
    found = text.take(r"(?:the )?(most|highest|maximum|least|lowest|fewest|minimum)(?: number of)?")
    if found:
        ordered, q.direction = True, "asc" if found[1] in ("least", "lowest", "fewest", "minimum") else "desc"
    ranked = bool(text.take("rank|ranked|ranking|sort|sorted|order")) or ordered

    listed = text.take(r"(?:which|what|all|list) (?:the )?departments(?: do we have| are there| exist)?|list (?:of )?departments"
                       r"|how many departments(?: do we have| are there)?")
    if listed:
        q.kind, q.topic, q.group, q.direction = "headcount", "employee_information", "department", "desc"
        return q if _only_filler(text, {"we"}) and scope in (None, "company") and not period else None
    found = text.take(rf"(?:by|per|in each|for each|each|in every|every|across|which|grouped by) ({_GROUP})s?(?: wise)?"
                      rf"|({_GROUP}) ?wise|(monthly)")
    if found:
        q.group = "month" if found[3] else _GROUPS[found[1] or found[2]]
    elif text.take(r"department(?= (?:headcount|attendance))"):
        q.group = "department"
    found = text.take(rf"(?:on |on a |on an )?({'|'.join(_DAYS)})s?")
    if found:
        q.weekday = found[1].title()

    asks_rate = text.take("percentage|percent|rate|ratio") and "percentage"
    asks_rate = asks_rate or (text.take(r"(?:what (?:is|are) the )?(?:probability|chance|chances|likelihood|odds)(?: that| of)?") and "probability")
    average = bool(text.take("average|avg|mean"))
    trend = bool(text.take("trend|trends"))
    if trend:
        q.group = q.group or "month"
    status = _take_status(text)

    # --- Employees ---
    if status is None and not period and not asks_rate:
        if text.take("tenure|experience|years of service") and average and scope != "me":
            q.kind, q.topic = "tenure", "employee_information"
            return q if _only_filler(text) else None
        if not average and scope != "me" and text.take(r"headcount|(?:how many|number of|count of|total) (?:employees|people|staff|members)"):
            q.kind, q.topic = "headcount", "employee_information"
            return q if _only_filler(text, {"we", "work", "working"}) else None

    # --- Leave days ---
    leave = text.take(r"(?:(casual|sick|earned) )?(?:leave days|leaves|leave|days of leave)(?: days)?") if status is None else None
    if leave:
        q.topic, q.leave_type = "leave", leave[1]
        if q.weekday:
            return None
        used = bool(text.take("taken|took|used|availed|consumed|utilised|utilized"))
        if asks_rate == "percentage" and used and scope == "me" and not q.group and not ranked:
            q.kind = "used"
            whole_year = not period or q.period in ("this year", str(today.year))
            return q if whole_year and _only_filler(text) else None
        if asks_rate or not (used or trend or ranked):
            return None
        per_person = average and bool(text.take(r"per (?:person|employee|head)")) or average
        if ranked and not q.group and scope != "me":
            q.kind, q.group = "leave_days", "employee_no"
        elif scope == "me" or q.group or per_person or scope or trend:
            q.kind = "leave_average" if per_person else "leave_days"
        if per_person and scope == "me":
            return None
        return q if q.kind and _only_filler(text) else None

    # --- Attendance ---
    attendance = bool(text.take("attendance(?: summary| report| details| record| records| status)?"))
    q.topic = "leave" if status == "on_leave" else "attendance"
    if attendance and status:
        return None
    if status is None and not attendance:
        return None
    if period and q.start > today and status != "on_leave":
        return None
    q.status = status or "present"
    if asks_rate:
        q.kind = "rate"
        if asks_rate == "probability" and scope is None:
            text.take("an employee is|employee is|an employee|someone is|someone")
        q.period = q.period if period else "this year"
        if asks_rate == "probability":
            q.filters = [{"probability": True}]
        if ranked and not q.group and scope != "me":
            q.group = "employee_no"
        if scope is None and not (q.group or asks_rate == "probability"):
            return None
        return q if _only_filler(text, {"that"}) else None
    if attendance:
        q.kind, q.status = "attendance", None
        if average or (scope is None and not q.group):
            return None
        return q if _only_filler(text, {"summary"}) else None
    how_many_people = bool(text.take("how many (?:employees|people|staff|members)|number of (?:employees|people)"))
    asks_who = bool(re.search(r" (who|which|list|show|employees|people|everyone) ", text.left))
    if average:
        return None
    if how_many_people:
        q.kind = "people"
    elif scope == "me":
        q.kind = "days"
        if not (re.search(r" (how many|number of|total|days|times) ", text.left) or q.group) or status == "on_leave":
            return None
        text.take("times|time")
    elif q.group:
        q.kind = "days"
    elif asks_who or ranked:
        q.kind = "who"
    if status == "on_leave" and ranked and q.kind == "who":
        return None
    if not period and q.kind in ("people", "who") and not ranked:
        q.start = q.end = today  # "who is absent" means now
        q.period = "today"
    return q if q.kind and _only_filler(text) else None


def _only_filler(text: _Text, also: frozenset | set = frozenset()) -> bool:
    return set(text.left.split()) - {"how"} <= _FILLER | set(also)


# --- Answering --------------------------------------------------------------

def _plural(value: Any, unit: str = "day") -> str:
    return f"{value:g} {unit}{'' if value == 1 else 's'}"


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    cells = [["" if c is None else str(c) for c in row] for row in rows]
    return "\n".join("| " + " | ".join(r) + " |" for r in [headers, ["---"] * len(headers), *cells])


_TITLES = {"employee_no": "Employee", "department": "Department", "designation": "Designation", "location": "Location",
           "gender": "Gender", "month": "Month", "weekday": "Weekday", "leave_type": "Leave type"}


def _label(group: dict, by: str) -> str:
    if by == "employee_no":
        return f"{group['name']} ({group['employee_no']})"
    if by == "month":
        return f"{calendar.month_abbr[int(group['month'][5:])]} {group['month'][:4]}"
    return str(group[by])


class _Answer:
    def __init__(self, q: Question, caller: dict, token: Optional[str]) -> None:
        self.q, self.caller, self.token, self.results = q, caller, token, []
        wide = caller.get("role") in ("hr", "executive")
        scope = q.scope or ("company" if wide else "team")
        self.scope = "team" if scope == "department" else scope
        # Only a head of department's reports are the same people as "my department".
        self.usable = scope != "department" or caller.get("role") == "hod"
        self.where = {"me": "you", "team": "your team", "company": "the company"}[self.scope]

    async def ask(self, dataset: str, **request: Any) -> dict:
        q = self.q
        if dataset != "employees" and "start_date" not in request and q.start:
            request.update(start_date=q.start.isoformat(), end_date=q.end.isoformat())
        arguments = {"dataset": dataset, "scope": self.scope, **request}
        result = await analyze_hr_data(caller=self.caller, token=self.token, **arguments)
        self.results.append({"tool": "analyze_hr_data", "arguments": arguments, "result": result})
        if result.get("error"):
            raise LookupError(result["error"])
        return result

    def sorting(self, by: str) -> dict:
        if self.q.group in ("month", "weekday"):
            return {"by": self.q.group, "direction": "asc"}
        return {"by": by, "direction": self.q.direction}

    def more(self, result: dict) -> str:
        left = result.get("more_groups_not_shown") or result.get("more_rows_not_shown")
        return f"\n\n{left} more not shown." if left else ""

    def grouped(self, result: dict, columns: dict[str, Any]) -> str:
        by = self.q.group
        rows = [[_label(g, by), *(show(g) for show in columns.values())] for g in result["groups"]]
        return _table([_TITLES[by], *columns], rows) + self.more(result)

    async def headcount(self) -> str:
        q = self.q
        if not q.group:
            n = (await self.ask("employees", metrics=[{"type": "count"}]))["overall"]["count"]
            return f"There {'is' if n == 1 else 'are'} **{_plural(n, 'employee')}** in {self.where}."
        result = await self.ask("employees", group_by=[q.group], metrics=[{"type": "count"}, {"type": "share_of_total"}],
                                sort=self.sorting("count"), limit=q.limit)
        return (f"**{_plural(result['overall']['count'], 'employee')}** in {self.where}, by {_TITLES[q.group].lower()}:\n\n"
                + self.grouped(result, {"Employees": lambda g: g["count"], "Share": lambda g: f"{g['share_of_total']['percent']}%"}))

    async def tenure(self) -> str:
        q, metrics = self.q, [{"type": "avg", "field": "tenure_years"}, {"type": "count"}]
        if not q.group:
            return f"The average tenure in {self.where} is **{(await self.ask('employees', metrics=metrics))['overall']['avg_tenure_years']} years**."
        result = await self.ask("employees", group_by=[q.group], metrics=metrics, sort=self.sorting("avg_tenure_years"), limit=q.limit)
        return (f"Average tenure in {self.where} is **{result['overall']['avg_tenure_years']} years**:\n\n" + self.grouped(
            result, {"Average years": lambda g: g["avg_tenure_years"], "Employees": lambda g: g["count"]}))

    def _leave_filters(self) -> list[dict]:
        kind = [{"field": "leave_type", "value": self.q.leave_type}] if self.q.leave_type else []
        return [{"field": "status", "value": "availed"}, *kind]

    async def leave_days(self) -> str:
        q, metric = self.q, {"type": "sum", "field": "days"}
        what = f"{q.leave_type + ' ' if q.leave_type else ''}leave"
        subject = "You have" if self.scope == "me" else f"{self.where[0].upper()}{self.where[1:]} has"
        result = await self.ask("leave", filters=self._leave_filters(), metrics=[metric], **(
            {"group_by": [q.group], "sort": self.sorting("sum_days"), "limit": q.limit} if q.group else {}))
        head = f"{subject} **{_plural(result['overall']['sum_days'])}** of approved {what} for {q.period}"
        if not q.group:
            return head + "."
        return f"{head}:\n\n" + self.grouped(result, {"Days": lambda g: g["sum_days"]})

    async def leave_average(self) -> str:
        q, metrics = self.q, [{"type": "sum_per_person", "field": "days"}, {"type": "sum", "field": "days"}]
        result = await self.ask("leave", filters=self._leave_filters(), metrics=metrics, **(
            {"group_by": [q.group], "sort": self.sorting("days_per_person"), "limit": q.limit} if q.group else {}))
        head = (f"On average, each person in {self.where} has **{_plural(result['overall']['days_per_person'])}** of approved "
                f"{q.leave_type + ' ' if q.leave_type else ''}leave for {q.period}")
        if not q.group:
            return head + "."
        return f"{head}:\n\n" + self.grouped(result, {
            "Average days per person": lambda g: g["days_per_person"], "Total days": lambda g: g["sum_days"]})

    async def used(self) -> Optional[str]:
        q = self.q
        year = date.today().year
        result = await self.ask("leave_balance", start_date=f"{year}-01-01", end_date=f"{year}-12-31",
                                filters=[{"field": "leave_type", "value": q.leave_type}] if q.leave_type else [],
                                metrics=[{"type": "sum", "field": "consumed"}, {"type": "sum", "field": "granted"}])
        used, granted = result["overall"]["sum_consumed"], result["overall"]["sum_granted"]
        if not granted:
            return None
        percent = round(used / granted * 100, 2)
        self.results.append({"tool": "calculate", "arguments": {"expression": f"{used} / {granted} * 100"}, "result": {"result": percent}})
        return (f"You have used **{percent:g}%** of your {q.leave_type + ' ' if q.leave_type else ''}leave for {year}: "
                f"{used:g} of {_plural(granted)}.")

    def _day_filters(self) -> list[dict]:
        return [_WORKING_DAY, *([{"field": "weekday", "value": self.q.weekday}] if self.q.weekday else [])]

    def _on_day(self) -> str:
        return f" on {self.q.weekday}s" if self.q.weekday else ""

    async def rate(self) -> str:
        q, said = self.q, _SAID[self.q.status]
        metric = {"type": "rate", "name": "rate", "filters": _MATCH[q.status]}
        result = await self.ask("attendance", filters=self._day_filters(), metrics=[metric], **(
            {"group_by": [q.group], "sort": self.sorting("rate"), "limit": q.limit} if q.group else {}))
        total = result["overall"]["rate"]
        if not total["out_of"]:
            return f"There are no working days recorded for {self.where}{self._on_day()} {q.period}."
        counts = f"{total['matching']:,} of {total['out_of']:,} working days"
        if q.filters:
            who = "you are" if self.scope == "me" else f"someone in {self.where} is"
            head = (f"The probability that {who} {said}{self._on_day()} is **{total['percent']}%** ({total['probability']}): "
                    f"{counts} {q.period}. This is how often it happened, not a prediction")
        elif q.status == "present":
            whose = {"me": "Your", "team": "Your team's", "company": "The company's"}[self.scope]
            head = f"{whose} attendance{self._on_day()} is **{total['percent']}%** {q.period}: present on {counts}"
        else:
            verb = "You were" if self.scope == "me" else f"{self.where[0].upper()}{self.where[1:]} was"
            head = f"{verb} {said}{self._on_day()} on **{total['percent']}%** of working days {q.period}: {counts}"
        if not q.group:
            return head + "."
        return f"{head}.\n\n" + self.grouped(result, {
            "Percent": lambda g: "-" if g["rate"]["percent"] is None else f"{g['rate']['percent']}%",
            "Days": lambda g: f"{g['rate']['matching']} of {g['rate']['out_of']}"})

    async def attendance(self) -> str:
        q = self.q
        if q.group is None and self.scope != "me":
            q.group = "department" if self.scope == "company" else "employee_no"
        metrics = [{"type": "count", "name": s, "filters": _MATCH[s]} for s in ("present", "absent", "on_leave", "late")]
        metrics.append({"type": "rate", "name": "rate", "filters": _MATCH["present"]})
        by_name = q.group in ("employee_no", "department")
        result = await self.ask("attendance", filters=self._day_filters(), metrics=metrics, **(
            {"group_by": [q.group], "sort": self.sorting("rate"), "limit": q.limit} if q.group else {}))
        total = result["overall"]
        if not total["rate"]["out_of"]:
            return f"There are no working days recorded for {self.where} {q.period}."
        whose = {"me": "Your", "team": "Your team's", "company": "The company's"}[self.scope]
        head = (f"{whose} attendance {q.period} is **{total['rate']['percent']}%**: {total['present']:,} present, "
                f"{total['absent']:,} absent, {total['on_leave']:,} on leave, {total['late']:,} late")
        if not q.group:
            return head + "."
        return f"{head}.\n\n" + self.grouped(result, {
            "Present": lambda g: g["present"], "Absent": lambda g: g["absent"], "On leave": lambda g: g["on_leave"],
            "Late": lambda g: g["late"],
            "Attendance": lambda g: "-" if g["rate"]["percent"] is None else f"{g['rate']['percent']}%"})

    async def days(self) -> str:
        q, said = self.q, _SAID[self.q.status]
        result = await self.ask("attendance", filters=self._day_filters(), metrics=[
            {"type": "count", "name": "days", "filters": _MATCH[q.status]}], **(
            {"group_by": [q.group], "sort": self.sorting("days"), "limit": q.limit} if q.group else {}))
        n = result["overall"]["days"]
        subject = "You were" if self.scope == "me" else f"People in {self.where} were"
        head = f"{subject} {said}{self._on_day()} on **{_plural(n)}** {q.period}"
        return f"{head}." if not q.group else f"{head}:\n\n" + self.grouped(result, {"Days": lambda g: g["days"]})

    async def people(self) -> Optional[str]:
        q, said = self.q, _SAID[self.q.status]
        if q.status == "on_leave" and q.end and q.end > date.today():
            return await self.who()  # attendance stops at today; booked leave doesn't
        metric = {"type": "people_rate", "name": "share", "filters": _MATCH[q.status]}
        result = await self.ask("attendance", filters=self._day_filters(), metrics=[metric], **(
            {"group_by": [q.group], "sort": self.sorting("share"), "limit": q.limit} if q.group else {}))
        share = result["overall"]["share"]
        head = f"**{share['matching']} of {_plural(share['out_of'], 'employee')}** in {self.where} ({share['percent']}%) {'was' if share['matching'] == 1 else 'were'} {said}{self._on_day()} {q.period}"
        if not q.group:
            return head + "."
        return f"{head}:\n\n" + self.grouped(result, {"Employees": lambda g: g["share"]["matching"], "Out of": lambda g: g["share"]["out_of"]})

    async def who(self) -> str:
        q, said = self.q, _SAID[self.q.status]
        if q.status == "on_leave" and q.end and q.end >= date.today():
            # Leave that has started or is booked: any request overlapping the period.
            result = await self.ask(
                "leave", start_date=(q.start - timedelta(120)).isoformat(), end_date=q.end.isoformat(),
                filters=[{"field": "end_date", "operator": "gte", "value": q.start.isoformat()},
                         {"field": "status", "operator": "in", "value": ["availed", "pending"]}],
                fields=["name", "employee_no", "department", "leave_type", "start_date", "end_date", "days", "status"],
                sort={"by": "start_date", "direction": "asc"}, limit=_LIST_LIMIT)
            if not result["rows"]:
                return f"Nobody in {self.where} has leave booked for {q.period}."
            rows = [[f"{r['name']} ({r['employee_no']})", r["department"], r["leave_type"], r["start_date"], r["end_date"],
                     r["days"], "Approved" if r["status"] == "availed" else "Pending"] for r in result["rows"]]
            count = "" if result.get("more_rows_not_shown") else f": **{_plural(len({r['employee_no'] for r in result['rows']}), 'employee')}**"
            return (f"Leave in {self.where} for {q.period}{count}\n\n" + _table(
                ["Employee", "Department", "Leave type", "From", "To", "Days", "Status"], rows) + self.more(result))
        q.group = "employee_no"
        result = await self.ask("attendance", filters=self._day_filters(), group_by=["employee_no"], limit=q.limit, metrics=[
            {"type": "count", "name": "days", "filters": _MATCH[q.status]}], sort=self.sorting("days"),
            having=[] if q.direction == "asc" else [{"metric": "days", "operator": "gt", "value": 0}])
        if not result["groups"]:
            return f"Nobody in {self.where} was {said}{self._on_day()} {q.period}."
        if q.start and q.start == q.end:
            return (f"**{_plural(result['group_count'], 'person') if result['group_count'] == 1 else str(result['group_count']) + ' people'}** "
                    f"in {self.where} {'was' if result['group_count'] == 1 else 'were'} {said} {q.period}:\n\n"
                    + "\n".join(f"- {_label(g, 'employee_no')}" for g in result["groups"]) + self.more(result))
        return f"Days {said}{self._on_day()} in {self.where} {q.period}:\n\n" + self.grouped(result, {"Days": lambda g: g["days"]})

    async def _employee_tool(self, name: str) -> dict:
        from app.agents.employee import tool_calling_tools as tools

        me = self.caller["employee_id"]
        result = await getattr(tools, name)(me, caller=self.caller, token=self.token)
        self.results.append({"tool": name, "arguments": {"employee_no": me}, "result": result})
        if result.get("error"):
            raise LookupError(result["error"])
        return result

    async def manager(self) -> Optional[str]:
        profile = await self._employee_tool("get_employee_profile")
        profile = profile.get("profile", profile)
        if not profile.get("manager_name"):
            return "You have no reporting manager on record."
        return f"Your reporting manager is **{profile['manager_name']}** ({profile.get('reporting_manager_id')})."

    async def profile(self) -> str:
        profile = await self._employee_tool("get_employee_profile")
        profile = profile.get("profile", profile)
        shown = (("Name", "name"), ("Employee ID", "employee_id"), ("Designation", "designation"), ("Department", "department"),
                 ("Manager", "manager_name"), ("Joining date", "joining_date"), ("Location", "office_location"),
                 ("Email", "official_email"), ("Status", "employment_status"))
        return "Here is your profile:\n\n" + _table(["Detail", "Value"], [[t, profile[k]] for t, k in shown if profile.get(k)])

    async def reports(self) -> str:
        found = (await self._employee_tool("get_reporting_hierarchy")).get("direct_reports") or []
        if not found:
            return "Nobody reports to you directly."
        return f"**{len(found)}** {'person reports' if len(found) == 1 else 'people report'} to you directly:\n\n" + _table(
            ["Employee", "Designation"], [[f"{r.get('name')} ({r.get('employee_id')})", r.get("designation")] for r in found])


async def answer(caller: dict, message: str, token: Optional[str]) -> Optional[tuple[str, list[dict]]]:
    """(answer, the results behind it), or None to let the LLM handle it."""
    q = read_question(message)
    if q is None:
        return None
    work = _Answer(q, caller, token)
    if not work.usable:
        return None
    try:
        text = await getattr(work, q.kind)()
    except LookupError as exc:
        if caller.get("role") == "employee" and work.scope != "me" and re.search("not authorized|nobody reports", str(exc)):
            return "You're only authorised to see your own records. You can ask the same thing about yourself.", work.results
        if "not authorized" in str(exc):
            return ("You're not authorised to see company-wide figures. You can ask about yourself"
                    " or your team instead."), work.results
        if "nobody reports to you" in str(exc):
            return "Nobody reports to you, so there is no team to show. You can ask about yourself instead.", work.results
        return None
    return (text, work.results) if text else None
