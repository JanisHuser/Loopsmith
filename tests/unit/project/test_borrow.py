import pytest

from app.core import store
from app.core.plugins import Import, Requirement, Story, Ticket
from app.project import borrow, tickets


@pytest.fixture
def p(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    return store.create_project("p", "x")


def req(key="r1", title="Adds", criteria=("1+1 is 2",), **kw):
    return Requirement(key, title, list(criteria), **kw)


def with_feature(p, status="active"):
    p["plan"] = {"contract": "", "tasks": [], "features": [{"id": "F1", "goal": "g", "status": status,
                                                           "requirements": [], "stories": []}]}


def test_requirements_and_stories_arrive_linked(p):
    r = borrow.apply(p, "cg", Import([req(priority="should", kind="non_functional")],
                                     [Story("s1", "Sum", "User", "add", "it is right", ["r1", "nope"], ["overflow"])]))
    assert r["created"] == ["REQ-1 Adds", "US-1 Sum"] and not r["updated"]
    got = p["requirements"][0]
    assert (got["priority"], got["kind"], got["source"]) == ("should", "non_functional", {"plugin": "cg", "key": "r1"})
    assert p["stories"][0]["requirements"] == ["REQ-1"] and p["stories"][0]["story"]["as_a"] == "User"


def test_importing_again_keeps_the_verdict_of_what_did_not_change(p):
    borrow.apply(p, "cg", Import([req(), req("r2", "Subtracts", ["2-1 is 1"])]))
    for r in p["requirements"]:
        r.update(check={"command": "true"}, result={"passed": True})
    store.save(p)
    p = store.load(p["id"])
    out = borrow.apply(p, "cg", Import([req(), req("r2", "Takes away", ["2-1 is 1"])]))
    assert out["unchanged"] == 1 and out["updated"] == ["REQ-2 Takes away"]
    assert p["requirements"][0]["result"] == {"passed": True} and p["requirements"][1]["result"] is None


def test_nothing_is_deleted_and_the_users_own_items_stay(p):
    p["requirements"] = [{"id": "REQ-1", "title": "Mine", "acceptance_criteria": ["a"]}]
    borrow.apply(p, "cg", Import([req(), req("r2", "Other")]))
    out = borrow.apply(p, "cg", Import([req()]))
    assert out["gone"] == ["REQ-3 Other"]
    assert [r["title"] for r in p["requirements"]] == ["Mine", "Adds", "Other"]


def test_a_requirement_that_lost_its_source_is_found_by_its_title(p):
    p["requirements"] = [{"id": "REQ-1", "title": "Adds", "acceptance_criteria": ["old"]}]
    assert borrow.apply(p, "cg", Import([req()]))["updated"] == ["REQ-1 Adds"]
    assert len(p["requirements"]) == 1


def test_unusable_items_are_named(p):
    out = borrow.apply(p, "cg", Import([req(criteria=()), req("", "No key"), req("r2", "A"), req("r2", "B")],
                                       notes=["from the source"]))
    assert out["created"] == ["REQ-1 A"] and len(out["notes"]) == 4


def test_tickets_wait_for_a_feature_that_is_being_built(p):
    given = Import(tickets=[Ticket("1", "Fix")])
    for status in (None, "pending", "done"):
        if status:
            with_feature(p, status)
        assert "Import again" in borrow.apply(p, "gh", given)["notes"][0] and not tickets.all_(p)


def test_tickets_join_the_active_feature_with_their_dependencies(p):
    with_feature(p)
    given = Import(tickets=[Ticket("2", "Second", depends_on=["1"]), Ticket("1", "First", type="bug", priority="A")])
    assert len(borrow.apply(p, "gh", given)["created"]) == 2
    second, first = tickets.all_(p)
    assert (second["depends_on"], second["status"]) == ([first["id"]], "backlog")
    assert (first["status"], first["type"], first["priority"], first["feature"]) == ("ready", "bug", "A", "F1")
    given.tickets[1].title = "First!"
    out = borrow.apply(p, "gh", given)
    assert out["updated"] == [f"{first['id']} First!"] and len(tickets.all_(p)) == 2


def test_a_ticket_in_work_is_left_alone(p):
    with_feature(p)
    borrow.apply(p, "gh", Import(tickets=[Ticket("1", "Fix")]))
    t = tickets.all_(p)[0]
    t["status"] = "in_progress"
    assert borrow.apply(p, "gh", Import(tickets=[Ticket("1", "Other")]))["unchanged"] == 1 and t["title"] == "Fix"


def test_a_dependency_cycle_in_the_source_is_a_note(p):
    with_feature(p)
    given = [Ticket("1", "A", depends_on=["2"]), Ticket("2", "B", depends_on=["1"])]
    out = borrow.apply(p, "gh", Import(tickets=given))
    assert len(out["notes"]) == 1
