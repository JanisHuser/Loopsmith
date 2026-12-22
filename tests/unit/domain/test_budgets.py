import pytest

from app.domain import budgets


def test_counts_only_go_up_and_a_grant_is_recorded_not_reset():
    t: dict = {}
    for _ in range(3):
        budgets.spend(t, "failures")
    budgets.spend(t, "runs")
    g = budgets.grant(t, "user", "given to the worker by the user")
    assert g["by"] == "user" and g["failures"] == 3
    budgets.spend(t, "failures")
    assert budgets.since_grant(t, "failures") == 1 and budgets.used(t) == {"runs": 1, "failures": 4, "grants": 1}
    assert budgets.grants(t) == [g] and budgets.grants({}) == []


def test_a_grant_recorded_later_says_where_the_counters_stood():
    t: dict = {}
    for _ in range(4):
        budgets.spend(t, "failures")
    g = budgets.grant(t, "scrum-master", "reopened after it was done", {"failures": 2, "runs": 9})
    assert (g["failures"], g["runs"]) == (2, 0) and budgets.since_grant(t, "failures") == 2  # never above what is used


def test_reading_a_ticket_without_a_ledger_changes_nothing():
    t: dict = {}
    assert budgets.since_grant(t, "runs") == 0 and budgets.used(t)["grants"] == 0 and t == {}
    with pytest.raises(ValueError):
        budgets.spend(t, "minutes")
