"""Picks the topic without an LLM call when it is obvious."""
from __future__ import annotations

import re
from typing import Optional

from app.agents.shared.instant import read_question
from app.agents.shared.quick_answers import words

# Each topic's own words. A message that uses two topics' words is left to the LLM.
_TOPICS = {
    "leave": set("leave leaves vacation pto".split()),
    "attendance": set("attendance absent absence absences present late punch punches shift clock clocked checkin "
                      "checkout overtime".split()),
    "employee_information": set("manager managers designation designations headcount tenure joining joined experience "
                                "profile reportees".split()),
}
_NEUTRAL = set("""
a about all am an and any are as at average avg balance balances been being between by calculate can casual chart check
compare comparison could count current currently date day days december department departments descending ascending
did display do does each earned employee employees entire every february january march april may june july august
september october november find first for friday from get give had has have highest history hours how i i'm in is
kindly know last least left list lowest many maximum me mean median minimum monday month monthly months more most much
my need number of on onwards or order our over overall people per percent percentage please pending probability
chance likelihood quarter rank ranked ranking rate ratio remaining report saturday see share show sick so sort sorted
staff status sum summary sunday take taken team tell than that the their then there this thursday till to today
top bottom total totals trend tuesday type types until up used used view want was week weekday weekly weeks were
wednesday what whats when which who whole will with within work worked working year yearly years yesterday you
available taking took wise organization organisation company across group grouped
""".split()) - {"their", "that", "there", "then", "so"}
# "leave" can also mean to resign.
_RESIGNING = re.compile(r"\b(leave|leaves|leaving) (the|this|our) (company|organi[sz]ation|team|department)\b"
                        r"|\b(will|to|going to) leave\b|\b(can|could|may) i leave\b")


def obvious_topic(message: str, *, talking_about_someone: bool = False) -> Optional[str]:
    """The one topic this message is plainly about, or None to ask the LLM."""
    question = read_question(message)
    if question is not None:
        return question.topic
    asked = words(message)
    topics = {t for t, vocabulary in _TOPICS.items() if vocabulary & set(asked)}
    if len(topics) != 1 or _RESIGNING.search(message.lower()):
        return None
    # After a question about Priya, "leave balance?" may still mean Priya's.
    if talking_about_someone and not {"i", "my", "i'm"} & set(asked):
        return None
    known = _NEUTRAL | set().union(*_TOPICS.values())
    return topics.pop() if all(w in known or w.isdigit() for w in asked) else None
