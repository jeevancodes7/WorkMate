"""The synthetic company used by the POC: who exists, what they do and who they report to."""
from __future__ import annotations

import random
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional

SEED = 20260101
HEADCOUNT = 120
FIRST_EMPLOYEE_NUMBER = 1001

# department -> (head's title, manager title, staff titles)
DEPARTMENTS: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "Software Development": ("Head of Engineering", "Engineering Manager",
                             ("Software Engineer", "Senior Software Engineer", "QA Engineer", "DevOps Engineer")),
    "Network Engineering": ("Head of Network Engineering", "Network Manager",
                            ("Network Engineer", "Senior Network Engineer", "RF Engineer")),
    "Project Management": ("Head of Projects", "Project Manager", ("Project Coordinator", "Business Analyst")),
    "Human Resources": ("Head of HR", "HR Manager", ("HR Executive", "Talent Partner")),
    "Finance": ("Head of Finance", "Finance Manager", ("Accountant", "Financial Analyst")),
    "Sales": ("Head of Sales", "Sales Manager", ("Account Executive", "Sales Analyst")),
}
LOCATIONS = ("Bangalore", "Hyderabad", "Pune", "Chennai")

_MALE = ("Aarav", "Rohan", "Karthik", "Vikram", "Arjun", "Nikhil", "Sanjay", "Imran", "Joseph", "Harish",
         "Manoj", "Deepak", "Farhan", "Gautam", "Varun", "Tarun")
_FEMALE = ("Ananya", "Divya", "Kavya", "Meera", "Priya", "Sneha", "Fatima", "Lakshmi", "Nisha", "Pooja",
           "Ritu", "Swathi", "Tara", "Isha", "Grace", "Neha")
_LAST = ("Menon", "Iyer", "Reddy", "Sharma", "Patel", "Das", "Khan", "Thomas", "Gowda", "Kulkarni",
         "Bose", "Verma", "Naidu", "Pillai", "Joshi", "Saxena")


@dataclass(frozen=True)
class Person:
    employee_no: str
    name: str
    gender: str
    department: str
    designation: str
    location: str
    role: str  # employee | manager | hod | hr | executive (security/.../roles.py)
    manager_no: Optional[str]


@lru_cache(maxsize=1)
def people() -> tuple[Person, ...]:
    """Everyone, in reporting order (a manager always precedes their reports)."""
    rng = random.Random(SEED)
    names = [(f"{first} {last}", gender)
             for firsts, gender in ((_MALE, "M"), (_FEMALE, "F")) for first in firsts for last in _LAST]
    rng.shuffle(names)
    result: list[Person] = []

    def add(department: str, designation: str, role: str, manager: Optional[Person]) -> Person:
        name, gender = names[len(result)]
        person = Person(
            employee_no=f"SYN{FIRST_EMPLOYEE_NUMBER + len(result)}", name=name, gender=gender,
            department=department, designation=designation, location=rng.choice(LOCATIONS), role=role,
            manager_no=manager.employee_no if manager else None,
        )
        result.append(person)
        return person

    founder = add("Management", "Founder", "executive", None)
    ceo = add("Management", "Chief Executive Officer", "executive", founder)
    # HR staff need company-wide access whatever their level.
    heads = {d: add(d, t[0], "hr" if d == "Human Resources" else "hod", ceo) for d, t in DEPARTMENTS.items()}
    managers = {d: [add(d, t[1], "hr" if d == "Human Resources" else "manager", heads[d]) for _ in range(2)]
                for d, t in DEPARTMENTS.items()}
    weights = [30, 25, 15, 8, 10, 12]
    while len(result) < HEADCOUNT:
        department = rng.choices(list(DEPARTMENTS), weights)[0]
        add(department, rng.choice(DEPARTMENTS[department][2]), "hr" if department == "Human Resources" else "employee",
            rng.choice(managers[department]))
    return tuple(result)


@lru_cache(maxsize=1)
def by_employee_no() -> dict[str, Person]:
    return {p.employee_no: p for p in people()}


def _summary(person: Person) -> dict[str, str]:
    return {"employee_id": person.employee_no, "name": person.name}


FOUNDER = _summary(people()[0])
CEO = _summary(people()[1])
DEPARTMENT_HEADS = {p.department: _summary(p) for p in people()[2:2 + len(DEPARTMENTS)]}


def demo_people() -> list[Person]:
    """One person per kind of access, for the UI's "view as" picker."""
    engineering = [p for p in people() if p.department == "Software Development"]
    manager = next(p for p in engineering if p.role == "manager")
    return [
        next(p for p in engineering if p.manager_no == manager.employee_no),
        manager,
        next(p for p in engineering if p.role == "hod"),
        next(p for p in people() if p.role == "hr"),
        people()[1],
    ]
