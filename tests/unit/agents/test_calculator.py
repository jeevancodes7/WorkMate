import pytest

from app.agents.shared.calculator import calculate


@pytest.mark.parametrize("expression,expected", [
    ("2 + 2", 4), ("10 / 4", 2.5), ("-(3 - 5) * 2", 4), ("sum([1, 2, 3])", 6), ("average([2, 4, 6])", 4.0),
    ("count([1, 2, 3, 4])", 4.0), ("median([1, 9, 2])", 2), ("min(4, 2, 8)", 2), ("max([4, 2, 8])", 8),
    ("percentage(25, 200)", 12.5), ("probability(3, 12)", 0.25), ("percent_change(20, 25)", 25.0),
    ("percent_change(20, 15)", -25.0), ("round(percentage(1, 3), 2)", 33.33), ("sqrt(16)", 4.0),
    ("sort_desc([2, 9, 4])", [9, 4, 2]), ("sort_asc([2, 9, 4])", [2, 4, 9]),
    ("date_diff('2024-03-16', '2026-03-16')", 730),
])
def test_known_expressions(expression, expected):
    assert calculate(expression) == {"result": expected}


@pytest.mark.parametrize("expression", [
    "__import__('os').system('echo hi')", "open('x')", "(1).__class__", "'a' * 1000000000", "9 ** 9 ** 9",
    "percentage(1, 0)", "average([])", "lambda: 1", "unknown(1)", "1 +",
])
def test_anything_else_is_an_error(expression):
    assert set(calculate(expression)) == {"error"}
