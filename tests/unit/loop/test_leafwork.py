import threading

import pytest

from app.core import config, store
from app.loop import (build, features, finish_gate, lanehalt, leafwork, pipeline, runner, supervision, ticket_qa,
                      workqueue)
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
    fresh = []
    monkeypatch.setattr(leafclones, "fresh_sandbox", lambda pid, sid, tid: fresh.append(tid))
    clones.ensure(project, "F1", BRANCH)
    with store.in_feature(project, "F1"):
        features.work_tickets(project, threading.Event(), "F1", "Feature F1", BRANCH)
    assert workqueue.wait_idle(20, pid=project)
    t1 = tickets.get(store.load(project), "TKT-1")
    assert runs.count("TKT-1") == 2 and t1["status"] == "done"
    assert t1["qa_fails"] == 0 and not t1.get("failures")  # the merge's failure is not the leaf's
    assert fresh == ["TKT-1"]  # the retry, not the first run, starts in a new sandbox
    assert any("TypeError" in c["text"] for c in t1["comments"])
    on_branch = git(clones.path(project, "F1"), "ls-tree", "-r", "--name-only", BRANCH).split()
    assert "TKT-1-1.py" in on_branch or "TKT-1-2.py" in on_branch


def test_a_leaf_whose_refresh_cannot_merge_starts_over_instead_of_failing_the_project(project, monkeypatch):
    """TKT-13's refresh conflicted in tests/test_repositories.py, the merge agent left markers, and the exception put
    the whole project into "error"."""
    calls = []
    monkeypatch.setattr(leafclones, "exists", lambda pid, sid, tid: True)
    monkeypatch.setattr(leafclones, "ensure", lambda pid, sid, tid: calls.append(("ensure", tid)))

    def conflict(pid, sid, tid):
        raise RuntimeError("the merge agent left conflicts in tests/test_repositories.py: both added tests\nmore")
    monkeypatch.setattr(leafclones, "refresh", conflict)
    monkeypatch.setattr(leafclones, "close", lambda pid, sid, tid: calls.append(("close", tid)))
    monkeypatch.setattr(leafclones, "fresh_sandbox", lambda pid, sid, tid: calls.append(("fresh", tid)))
    monkeypatch.setattr(features, "_work", lambda pid, ev, sid, t, label, branch, merge=None: calls.append(
        ("work", t["id"])))
    leafwork.job(project, threading.Event(), "F1", "TKT-1", "Feature F1", BRANCH)
    assert calls == [("ensure", "TKT-1"), ("close", "TKT-1"), ("ensure", "TKT-1"), ("fresh", "TKT-1"),
                     ("work", "TKT-1")]
    note = tickets.get(store.load(project), "TKT-1")["comments"][-1]["text"]
    assert "starts again from the feature branch" in note and "tests/test_repositories.py" in note
    assert "more" not in note  # the first line of the error only


def test_a_leaf_lane_counts_for_its_feature():
    assert leafwork.lane("F1", "TKT-7") == "F1/TKT-7"


def test_a_leaf_another_ticket_waits_for_stays_on_the_fast_server(project):
    p = store.load(project)
    assert not leafwork.awaited(p, "F1", "TKT-1")
    tickets.get(p, "TKT-2")["depends_on"] = ["TKT-1"]
    assert leafwork.awaited(p, "F1", "TKT-1") and not leafwork.awaited(p, "F1", "TKT-2")
    tickets.get(p, "TKT-2")["status"] = "done"
    assert not leafwork.awaited(p, "F1", "TKT-1")


@pytest.mark.parametrize("parallel", ["2", "1"])  # leaves side by side, or one after another
def test_leaves_failing_for_the_same_reason_halt_the_lane_until_it_is_settled(project, monkeypatch, parallel):
    monkeypatch.setenv("LEAF_PARALLEL", parallel)
    def builder(pid, stop_ev, role, instruction, focus=None, squash=None, ref=None):
        return {"ok": False, "result": "tests: FAIL\nModuleNotFoundError: No module named 'sqlalchemy'"}

    monkeypatch.setattr(build, "run_builder", builder)
    monkeypatch.setattr(supervision, "diagnose", lambda *a, **k: True)  # the ladder's own step: not this test's
    settled = []

    def settle(pid, stop_ev, sid, label, keys, tids):
        p = store.load(pid)
        settled.append((keys, tids, sorted(t["status"] for t in p["tickets"])))

        def fixed(p):  # stands in for the repair: the tickets are dealt with
            for t in p["tickets"]:
                tickets.set_status(p, t["id"], "cancelled", "test", "settled")
            return p
        store.mutate(pid, fixed)
        return {"fixed_by": "test"}
    monkeypatch.setattr(lanehalt, "settle", settle)
    clones.ensure(project, "F1", BRANCH)
    with store.in_feature(project, "F1"):
        features.work_tickets(project, threading.Event(), "F1", "Feature F1", BRANCH)
    assert workqueue.wait_idle(20, pid=project)
    assert len(settled) == 1
    keys, tids, statuses = settled[0]
    assert keys == ["missing:sqlalchemy"] and tids == ["TKT-1", "TKT-2"]
    assert not {"assigned", "in_progress", "review", "qa"} & set(statuses)  # nothing of the lane ran meanwhile



def test_the_builder_model_starts_from_the_feature_branch_after_the_leaf_models_runs_failed(project, monkeypatch):
    """The recipe manager's TKT-44: the builder model spent its whole run on what two 8B runs had left."""
    calls = []
    monkeypatch.setattr(leafclones, "exists", lambda pid, sid, tid: True)
    monkeypatch.setattr(leafclones, "ensure", lambda pid, sid, tid: calls.append("ensure"))
    monkeypatch.setattr(leafclones, "refresh", lambda pid, sid, tid: calls.append("refresh"))
    monkeypatch.setattr(leafclones, "close", lambda pid, sid, tid: calls.append("close"))
    monkeypatch.setattr(leafclones, "fresh_sandbox", lambda pid, sid, tid: calls.append("fresh"))
    seen = []
    monkeypatch.setattr(features, "_work", lambda pid, ev, sid, t, label, branch, merge=None: seen.append(
        features._instruction(store.load(pid), sid, tickets.get(store.load(pid), t["id"]))))

    def fail(p):
        t = tickets.get(p, "TKT-1")
        tickets.comment(p, "TKT-1", "leaf:TKT-1", "Checkpoint:\nNext steps: fix the mocks", kind="checkpoint")
        tickets.record_failure(t, "tests", "tests/test_a.py::test_a FAILED")
    store.mutate(project, fail)
    leafwork.job(project, threading.Event(), "F1", "TKT-1", "Feature F1", BRANCH)  # leaf_again: goes on in its clone
    assert calls == ["ensure", "refresh", "fresh"] and "fix the mocks" in seen[0]
    assert "THE LAST RUN ON THIS TICKET FAILED" in seen[0]
    calls.clear()
    store.mutate(project, fail)
    leafwork.job(project, threading.Event(), "F1", "TKT-1", "Feature F1", BRANCH)  # the builder model: a new clone
    assert calls == ["ensure", "close", "ensure"]  # close removed its sandbox too
    assert "their changes were DISCARDED" in seen[1] and "fix the mocks" not in seen[1]
    assert "THE LAST RUN ON THIS TICKET FAILED" not in seen[1]
    calls.clear()
    store.mutate(project, fail)  # the builder model failed too: its work stays for the diagnosis and the next run
    monkeypatch.setattr(supervision, "diagnose", lambda pid, ev, tid, keys: True)
    leafwork.job(project, threading.Event(), "F1", "TKT-1", "Feature F1", BRANCH)
    assert calls == ["ensure", "refresh", "fresh"]


def test_a_refresh_conflict_of_leaf_model_work_is_not_given_to_the_merge_agent(project, monkeypatch):
    """TKT-57: the merge agent merged an 8B draft that never passed, twice, and it still did not parse."""
    from app.workspace import branches
    seen = []
    monkeypatch.setattr(leafclones, "exists", lambda pid, sid, tid: True)
    monkeypatch.setattr(leafclones, "ensure", lambda pid, sid, tid: None)
    monkeypatch.setattr(leafclones, "fresh_sandbox", lambda pid, sid, tid: None)
    monkeypatch.setattr(leafclones, "refresh", lambda pid, sid, tid: seen.append(branches._resolver.get()))
    monkeypatch.setattr(features, "_work", lambda *a, **k: None)

    def agent(ws, source, files):
        return None
    with branches.resolving(agent):
        leafwork.job(project, threading.Event(), "F1", "TKT-1", "Feature F1", BRANCH)
        store.mutate(project, lambda p: tickets.get(p, "TKT-1")["history"].append(
            {"t": 1, "status": "in_progress", "by": "builder:TKT-1"}))
        leafwork.job(project, threading.Event(), "F1", "TKT-1", "Feature F1", BRANCH)
    assert seen == [None, agent]


def test_a_leaf_that_waited_for_qa_when_the_run_was_stopped_gets_no_other_worker_run(project, monkeypatch):
    """The recipe manager's vendor bug had finished and waited for QA at two restarts; each time it was built again,
    a run of the builder model for work that was done."""
    runs, checks = [], []

    def builder(pid, stop_ev, role, instruction, focus=None, squash=None, ref=None):
        tid = role.split(":")[1]
        runs.append(tid)
        (store.workspace(pid) / f"{tid}.py").write_text("x\n")
        store.git_commit(pid, f"{tid}: built")
        return {"ok": True, "result": "built", "report": {"summary": "built", "files_changed": [f"{tid}.py"]}}

    def qa(pid, stop_ev, tid, changed):
        checks.append((tid, changed))
        if tid == "TKT-1" and len([c for c in checks if c[0] == tid]) == 1:
            raise runner.Stopped()  # the restart comes while QA has it
        return True, []

    monkeypatch.setattr(build, "run_builder", builder)
    monkeypatch.setattr(ticket_qa, "check", qa)
    monkeypatch.setattr(finish_gate, "check", lambda pid, tid: {"passed": True, "text": ""})
    monkeypatch.setattr(leafclones, "fresh_sandbox", lambda pid, sid, tid: None)
    clones.ensure(project, "F1", BRANCH)
    for _ in range(2):
        with store.in_feature(project, "F1"):
            try:
                features.work_tickets(project, threading.Event(), "F1", "Feature F1", BRANCH)
            except runner.Stopped:
                pass
        assert workqueue.wait_idle(20, pid=project)
    t1 = tickets.get(store.load(project), "TKT-1")
    assert t1["status"] == "done" and runs.count("TKT-1") == 1 and "qa_due" not in t1
    assert [c for c in checks if c[0] == "TKT-1"][1] == ("TKT-1", ["TKT-1.py"])  # QA is told what the ticket changed
    assert any(h.get("note") == tickets.QA_DUE for h in t1["history"])
    assert "TKT-1.py" in git(clones.path(project, "F1"), "ls-tree", "-r", "--name-only", BRANCH).split()
