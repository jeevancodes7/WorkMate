"""app/orchestrator/state.py::new_state() -- employee_id normalization."""
from app.orchestrator.state import new_state


def test_new_state_uppercases_employee_id():
    state = new_state("hi", employee_id="emp1003")
    assert state["employee_id"] == "EMP1003"


def test_new_state_leaves_already_uppercase_employee_id_unchanged():
    state = new_state("hi", employee_id="EMP1003")
    assert state["employee_id"] == "EMP1003"


def test_new_state_leaves_none_employee_id_unchanged():
    state = new_state("hi", employee_id=None)
    assert state["employee_id"] is None
