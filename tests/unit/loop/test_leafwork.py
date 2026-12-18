import threading

import pytest

from app.core import config, store
from app.loop import build, features, finish_gate, leafwork, pipeline, ticket_qa, workqueue
from app.project import feature_plan, tickets
from app.workspace import clones, leafclones

from ..gitrepo import git

BRANCH = "loopsmith-ai/feature-1/a"


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("leafy", "test")
    p["requirements"] = [{"id": r, "title": r, "description": "", "acceptance_criteria": [], "priority": "must",
                          "verification": "automated"} for r in ("REQ-1", "REQ-2")]
    p["plan"] = {"stack": "py", "contract": "c", "tasks": [],
                 "features": [{"id": "F1", "goal": "a", "requirements": ["REQ-1", "REQ-2"]}]}
    feature_plan.normalize(p["plan"], ["REQ-1", "REQ-2"])
    for name, req in (("a", "REQ-1"), ("b", "REQ-2")):
        t = tickets.add(p, "F1", f"{name}()", "task", requirements=[req])
        t["files"] = [f"{name}.py"]
    store.save(p)
    pipeline.to_development(p["id"])
    monkeypatch.setattr(config, "WORKERS", 4, raising=False)
    monkeypatch.setenv("LEAF_PARALLEL", "2")
    return p["id"]


def file_of(t):
    return t["files"][0]


def test_two_leaves_with_disjoint_files_are_built_side_by_side_and_merged(project, monkeypatch):
    both = threading.Barrier(2, timeout=10)
    seen = []

    def builder(pid, stop_ev, role, instruction, focus=None, squash=None, ref=None):
        tid = role.split(":")[1]
        ws = store.workspace(pid)
        seen.append((tid, ws))
        (ws / file_of(tickets.get(store.load(pid), tid))).write_text(f"# {tid}\n")
        store.git_commit(pid, role)
        both.wait()  # both leaves are being built at the same time, or this times out
        return {"ok": True, "result": "built", "report": {"summary": "built", "files_changed": []}}

    monkeypatch.setattr(build, "run_builder", builder)
    monkeypatch.setattr(ticket_qa, "check", lambda *a: (True, []))
    gated = []
    monkeypatch.setattr(finish_gate, "check", lambda pid, tid: gated.append((tid, store.workspace(pid)))
                        or {"passed": True, "text": ""})
    clones.ensure(project, "F1", BRANCH)
    with store.in_feature(project, "F1"):
        n = features.work_tickets(project, threading.Event(), "F1", "Feature F1", BRANCH)
    assert workqueue.wait_idle(20, pid=project)
    assert n == 2
    assert {tid for tid, _ in seen} == {"TKT-1", "TKT-2"}
    assert all(ws == leafclones.path(project, "F1", tid) for tid, ws in seen)  # each in a clone of its own
    assert all(ws == clones.path(project, "F1") for _, ws in gated)  # checked again once merged
    p = store.load(project)
    assert [t["status"] for t in p["tickets"]] == ["done", "done"]
    on_branch = git(clones.path(project, "F1"), "ls-tree", "-r", "--name-only", BRANCH).split()
    assert {"a.py", "b.py"} <= set(on_branch)
    assert leafclones.listing(project, "F1") == []  # done leaves leave no clone behind


def test_a_leaf_red_after_the_merge_is_built_again_at_no_cost(project, monkeypatch):
    runs = []

    def builder(pid, stop_ev, role, instruction, focus=None, squash=None, ref=None):
        tid = role.split(":")[1]
        runs.append(tid)
        (store.workspace(pid) / f"{tid}-{len(runs)}.py").write_text("x\n")
        store.git_commit(pid, role)
        return {"ok": True, "result": "built", "report": {"summary": "built", "files_changed": []}}

    verdicts = {"TKT-1": [False, True]}

    def gate(pid, tid):
        ok = verdicts.get(tid, [True]).pop(0) if verdicts.get(tid) else True
        return {"passed": ok, "text": "" if ok else "TypeError: b() takes 1 argument"}

    monkeypatch.setattr(build, "run_builder", builder)
    monkeypatch.setattr(ticket_qa, "check", lambda *a: (True, []))
    monkeypatch.setattr(finish_gate, "check", gate)
    clones.ensure(project, "F1", BRANCH)
    with store.in_feature(project, "F1"):
        features.work_tickets(project, threading.Event(), "F1", "Feature F1", BRANCH)
    assert workqueue.wait_idle(20, pid=project)
    t1 = tickets.get(store.load(project), "TKT-1")
    assert runs.count("TKT-1") == 2 and t1["status"] == "done"
    assert t1["qa_fails"] == 0 and not t1.get("failures")  # the merge's failure is not the leaf's
    assert any("TypeError" in c["text"] for c in t1["comments"])
    on_branch = git(clones.path(project, "F1"), "ls-tree", "-r", "--name-only", BRANCH).split()
    assert "TKT-1-1.py" in on_branch or "TKT-1-2.py" in on_branch


def test_a_leaf_lane_counts_for_its_feature():
    assert leafwork.lane("F1", "TKT-7") == "F1/TKT-7"


def test_a_leaf_another_ticket_waits_for_stays_on_the_fast_server(project):
    p = store.load(project)
    assert not leafwork.awaited(p, "F1", "TKT-1")
    tickets.get(p, "TKT-2")["depends_on"] = ["TKT-1"]
    assert leafwork.awaited(p, "F1", "TKT-1") and not leafwork.awaited(p, "F1", "TKT-2")
    tickets.get(p, "TKT-2")["status"] = "done"
    assert not leafwork.awaited(p, "F1", "TKT-1")
