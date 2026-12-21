import pytest

from app.domain import tickets as machine


def test_every_status_is_in_the_table_and_every_target_is_a_status():
    from app.project.tickets import STATES
    assert set(machine.TRANSITIONS) == set(STATES)
    assert all(to in STATES for tos in machine.TRANSITIONS.values() for to in tos)


@pytest.mark.parametrize("frm,to", [("cancelled", "ready"), ("done", "ready"), ("done", "in_progress"),
                                    ("backlog", "in_progress"), ("backlog", "review"), ("ready", "qa"),
                                    ("failed", "in_progress"), ("qa", "assigned")])
def test_illegal_changes_raise(frm, to):
    with pytest.raises(machine.IllegalTransition, match=f"from {frm} to {to}"):
        machine.check({"id": "TKT-1", "status": frm}, to)


@pytest.mark.parametrize("frm,to", [("backlog", "ready"), ("ready", "assigned"), ("assigned", "in_progress"),
                                    ("in_progress", "review"), ("review", "qa"), ("qa", "done"), ("qa", "backlog"),
                                    ("done", "backlog"), ("in_progress", "ready"), ("failed", "assigned"),
                                    ("in_progress", "blocked"), ("blocked", "ready"), ("done", "done")])
def test_the_ways_through_are_allowed(frm, to):
    machine.check({"id": "TKT-1", "status": frm}, to)


def test_a_cancelled_ticket_stays_cancelled():
    assert not any(machine.allowed("cancelled", s) for s in machine.TRANSITIONS if s != "cancelled")
