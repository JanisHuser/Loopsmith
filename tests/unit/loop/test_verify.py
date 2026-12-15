import threading

import pytest

from app.core import store
from app.loop import features, verify

REQ = {"id": "REQ-1", "title": "r", "description": "", "acceptance_criteria": [], "verification": "review",
       "priority": "must", "check": None}


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("judged", "test")
    p["requirements"] = [dict(REQ)]
    store.save(p)
    return p["id"]


@pytest.fixture
def reviews(monkeypatch):
    """A reviewer that passes the requirement the first time and fails it ever after."""
    asked = []

    class Fickle:
        def __init__(self, pid, req, *a, **kw):
            asked.append(req["id"])

        def verdict(self):
            ok = len(asked) == 1
            return {"passed": ok, "outcome": "PASS" if ok else "FAIL", "evidence": f"review {len(asked)}"}

    monkeypatch.setattr(verify, "Reviewer", Fickle)
    return asked


def judge(pid, code, check=None):
    p = store.load(pid)
    return verify._judge(pid, threading.Event(), p, p["requirements"][0], check, "", code)


def test_a_pass_without_a_check_holds_while_the_code_is_the_same(project, reviews):
    assert judge(project, "c1")["passed"]
    for _ in range(2):
        kept = judge(project, "c1")
        assert kept["passed"] and kept["verdict"]["evidence"] == "review 1"
    assert reviews == ["REQ-1"]


def test_changed_or_unknown_code_is_reviewed_again(project, reviews):
    judge(project, "c1")
    assert not judge(project, "c2")["passed"] and len(reviews) == 2
    assert not judge(project, "c2")["passed"] and len(reviews) == 3  # only a pass is kept


def test_an_unknown_code_state_keeps_nothing(project, reviews):
    judge(project, "")
    assert not judge(project, "")["passed"] and len(reviews) == 2


def test_a_failing_check_beats_a_kept_pass(project, reviews):
    judge(project, "c1")
    assert not judge(project, "c1", {"exit": 1, "passed": False, "output": "boom"})["passed"]


def test_send_back_hands_on_the_tickets_the_reviewer_named(project, monkeypatch):
    seen = {}
    monkeypatch.setattr(features.tickets, "feature_findings", lambda *a, **kw: seen.update(kw) or [])
    failed = {"id": "REQ-1", "passed": False, "outcome": "FAIL", "check": None,
              "verdict": {"evidence": "no PDF", "fix_instructions": "add it", "tickets": ["TKT-3"]}}
    features.send_back(project, threading.Event(), "F1", [failed], [], {}, "F1 QA round 1")
    assert seen["concerned"] == {"REQ-1": ["TKT-3"]}


def test_a_requirements_code_is_what_its_tickets_changed(project, tmp_path):
    from app.project import tickets
    from tests.unit.gitrepo import commit, init
    p = store.load(project)
    p["plan"] = {"features": [{"id": "F2", "title": "Meal plans"}]}
    t = tickets.add(p, "F2", "meal plans", requirements=["REQ-1"])
    (tmp_path / "repo").mkdir()
    ws = init(tmp_path / "repo")
    commit(ws, {"recipe.py": "r = 1\n"}, "the skeleton")
    commit(ws, {"meal.py": "m = 1\n"}, f"{t['id']}: meal plans")
    whole = verify.treeguard.code_state(ws)
    mine = verify.req_code(ws, p, "REQ-1", whole)
    assert mine and mine != whole
    commit(ws, {"recipe.py": "r = 2\n"}, "Merge development: another feature's code")
    assert verify.req_code(ws, p, "REQ-1", verify.treeguard.code_state(ws)) == mine
    commit(ws, {"meal.py": "m = 2\n"}, "a fix")
    assert verify.req_code(ws, p, "REQ-1", verify.treeguard.code_state(ws)) != mine
    assert verify.req_code(ws, p, "REQ-9", whole) == whole  # no ticket of it changed a file
