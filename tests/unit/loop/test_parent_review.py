import threading

import pytest

from app.core import store
from app.loop import parent_review
from app.project import tickets


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("calc", "")

    def tree(p):
        top = tickets.add(p, "F1", "calculator")
        a = tickets.add(p, "F1", "add", parent=top["id"], files=["calc.py"], done_when=["tests/test_calc.py::test_add"])
        b = tickets.add(p, "F1", "docs", parent=top["id"], files=["README.md"], done_when=["tests/test_doc.py::test_x"])
        return top["id"], a["id"], b["id"]
    ids = store.mutate(p["id"], tree)
    return p["id"], ids


def done(pid, *tids):
    def go(p):
        for tid in tids:
            tickets.set_status(p, tid, "assigned", "w")
            tickets.submit(p, tid, "w")
            tickets.qa_pass(p, tid, "checks")
    store.mutate(pid, go)


def verdict(monkeypatch, v):
    asked = []

    class QA:
        def __init__(self, pid, tid, changed, info, **kw):
            asked.append((tid, changed))

        def verdict(self):
            return v
    monkeypatch.setattr(parent_review, "TicketQA", QA)
    return asked


def test_a_parent_is_due_once_all_its_leaves_are_done(project):
    pid, (top, a, b) = project
    done(pid, a)
    assert parent_review.due(store.load(pid), a) is None
    done(pid, b)
    assert parent_review.due(store.load(pid), b)["id"] == top
    assert parent_review.files_of(store.load(pid), tickets.get(store.load(pid), top)) == \
        ["calc.py", "tests/test_calc.py", "README.md", "tests/test_doc.py"]


def test_a_passed_review_is_not_asked_again(project, monkeypatch):
    pid, (top, a, b) = project
    done(pid, a, b)
    asked = verdict(monkeypatch, {"passed": True})
    assert parent_review.review(pid, threading.Event(), top, lambda f, p: None)
    assert asked[0][0] == top and parent_review.due(store.load(pid), a) is None


def test_a_finding_goes_back_to_the_leaf_whose_file_it_names(project, monkeypatch):
    pid, (top, a, b) = project
    done(pid, a, b)
    verdict(monkeypatch, {"passed": False, "evidence": "calc.py:3 adds strings", "fix_instructions": "cast to int"})
    assert not parent_review.review(pid, threading.Event(), top, lambda f, p: pytest.fail("not specified"))
    p = store.load(pid)
    assert tickets.get(p, a)["status"] == "ready" and tickets.get(p, b)["status"] == "done"  # reopened, priority A
    assert "calc.py:3" in tickets.get(p, a)["comments"][-1]["text"]


def test_a_finding_no_leaf_owns_becomes_a_new_leaf(project, monkeypatch):
    pid, (top, a, b) = project
    done(pid, a, b)
    verdict(monkeypatch, {"passed": False, "evidence": "there is no CLI help"})
    made = []
    assert not parent_review.review(pid, threading.Event(), top, lambda f, p: made.append((f, p["id"])) or "TKT-9")
    assert made == [("there is no CLI help", top)]
    assert "no CLI help" in tickets.get(store.load(pid), top)["comments"][-1]["text"]


def test_the_due_reviews_of_a_feature_are_its_parents_with_all_sub_tasks_done(project):
    pid, (top, a, b) = project
    assert parent_review.due_in(store.load(pid), "F1") == []
    done(pid, a, b)
    assert [x["id"] for x in parent_review.due_in(store.load(pid), "F1")] == [top]
