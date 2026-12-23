import re
import threading
from contextlib import contextmanager

import pytest

from app.workspace import branches
from app.core import config, store
from app.loop import pipeline, features
from app.loop import acceptance
from app.loop import actions
from app.loop import build
from app.agents import builder as builder_agent
from app.loop import ticket_qa
from app.project import clarify, feature_plan, stub_plan, ticket_failures, ticket_thread, tickets
from app.agents import base
from app.loop import verify
from app.workspace import clones, github, phases
from app.loop import runner, workqueue

from .. import plans
from ..gitrepo import git, story

REQS = ["REQ-1", "REQ-2"]


@pytest.fixture
def project(monkeypatch, tmp_path):
    """One agreed story `a` with REQ-1 and REQ-2: F0 and F1."""
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("featurey", "test")
    p["plan"] = plans.fill({"stack": "py", "contract": "c", "features": []})
    plans.agree(p, store.workspace(p["id"]), "a", *REQS)
    for r in p["requirements"]:
        r["check"] = {"command": f"bash {r['id']}.sh"}
    store.save(p)
    return p["id"]


def on_branch(pid, branch):
    """The project's workspace on the story's branch, as in its lane."""
    ws = store.workspace(pid)
    return story(ws, branch)


def scripted_verify(monkeypatch, rounds):
    """Each feature-wide verify call pops the next list of failing requirement ids."""
    calls = []

    def fake_verify(pid, stop_ev, scope=None, smoke_blocks=True, label=""):
        assert smoke_blocks is False  # features never let the smoke test block
        assert re.fullmatch(r"F\d+ r\d+", label)  # the matrix column of a feature QA round
        failing = rounds.pop(0)
        calls.append(scope)
        return [{"id": r, "passed": r not in failing, "check": {"exit": 1, "output": "boom"} if r in failing
                 else None, "verdict": None} for r in sorted(scope)], {}

    monkeypatch.setattr(verify, "verify", fake_verify)
    return calls


def scripted_workers(monkeypatch, verdicts=None):
    """Workers commit a file named after their ticket; ticket QA pops the next verdict (default: PASS)."""
    runs, checks = [], []

    def builder(pid, stop_ev, role, instruction, focus=None, ref=None):
        tid = role.split(":")[1]
        (store.workspace(pid) / f"{tid}.txt").write_text(instruction)
        runs.append((role, branches.current_branch(store.workspace(pid)), instruction))
        store.git_commit(pid, role)
        return {"ok": True, "result": f"built {tid}", "report": {"summary": f"built {tid}",
                                                                 "files_changed": [f"{tid}.txt"]}}

    def check(pid, stop_ev, tid, changed):
        p = store.load(pid)
        assert tickets.get(p, tid)["status"] == "qa" and changed == [f"{tid}.txt"]
        assert tickets.take(p, tickets.get(p, tid)["feature"], "w2") is None  # the feature is locked during QA
        checks.append((tid, branches.current_branch(store.workspace(pid))))
        return (verdicts or [(True, [])]).pop(0) if verdicts else (True, [])

    monkeypatch.setattr(build, "run_builder", builder)
    monkeypatch.setattr(ticket_qa, "check", check)
    return runs, checks


def on_dev(pid, name, branch="development"):
    return name in git(store.workspace(pid), "ls-tree", "--name-only", branch).split()


F1_BRANCH = "loopsmith-ai/feature-1/a"  # the fixture's feature F1


@contextmanager
def lane(pid, sid="F1", branch=F1_BRANCH):
    """Inside the block the project works in the feature's clone, as a feature job does."""
    clones.ensure(pid, sid, branch)
    with store.in_feature(pid, sid):
        yield


def test_feature_is_done_when_its_requirements_pass(project, monkeypatch):
    calls = scripted_verify(monkeypatch, [["REQ-2"], []])
    runs, checks = scripted_workers(monkeypatch)
    pipeline.to_development(project)
    with lane(project):
        assert features._rounds(project, threading.Event(), "F1", "Feature F1") is True
        assert on_dev(project, "TKT-1.txt", F1_BRANCH)  # built on the feature's branch, in its clone
    p = store.load(project)
    s = p["plan"]["features"][1]
    assert (s["status"], s["rounds"]) == ("done", 2)
    assert calls == [{"REQ-1", "REQ-2"}] * 2
    bug = p["tickets"][0]  # QA filed a priority-A bug for REQ-2; a worker built it and ticket QA passed it
    assert (bug["type"], bug["key"], bug["status"], bug["created_by"], bug["priority"]) == (
        "bug", "REQ-2", "done", "qa", "A")
    assert [c.get("kind") for c in bug["comments"]] == ["finding", "report"]
    assert "Requirement REQ-2 FAILS verification" in bug["comments"][0]["text"]
    assert [r[0] for r in runs] == ["builder:TKT-1"] and checks == [("TKT-1", F1_BRANCH)]
    assert bug["branch"] == F1_BRANCH
    assert not on_dev(project, "TKT-1.txt")  # development gets it when the feature ends


def test_an_answer_given_during_feature_qa_gets_its_ticket_built_in_the_next_round(project, monkeypatch):
    runs, _ = scripted_workers(monkeypatch)

    def fake_verify(pid, stop_ev, **kw):
        if not runs:
            store.mutate(pid, lambda p: tickets.add(p, "F1", "free to start now"))
        return [], {}
    monkeypatch.setattr(verify, "verify", fake_verify)
    pipeline.to_development(project)
    with lane(project):
        assert features._rounds(project, threading.Event(), "F1", "Feature F1") is True
    assert len(runs) == 1 and store.load(project)["plan"]["features"][1]["status"] == "done"


def test_after_a_tickets_qa_the_lane_is_back_at_its_tickets(project, monkeypatch):
    """Ticket QA ends on its own "review" step; the lane map would read that as the feature's Review and skip Gates."""
    steps = []
    scripted_workers(monkeypatch)
    qa = ticket_qa.check

    def check(pid, stop_ev, tid, changed):
        runner.step(pid, "review", f"QA: reviewing {tid} against its ticket")
        return qa(pid, stop_ev, tid, changed)
    monkeypatch.setattr(ticket_qa, "check", check)

    def fake_verify(pid, stop_ev, scope=None, smoke_blocks=True, label=""):
        steps.append(store.load(pid)["lanes"]["F1"]["step"])  # where the lane stands when its QA round starts
        return [{"id": r, "passed": True, "check": None, "verdict": None} for r in sorted(scope)], {}
    monkeypatch.setattr(verify, "verify", fake_verify)
    p = store.load(project)
    tickets.add(p, "F1", "x", requirements=["REQ-1"])
    store.save(p)
    pipeline.to_development(project)
    with lane(project):
        assert features._rounds(project, threading.Event(), "F1", "Feature F1") is True
    assert steps == ["tickets"]


def test_a_ticket_failing_qa_goes_back_with_priority_a_and_is_fixed_on_the_feature_branch(project, monkeypatch):
    p = store.load(project)
    tickets.add(p, "F1", "first", "story", requirements=["REQ-1"])
    tickets.add(p, "F1", "second", "story", requirements=["REQ-2"])
    store.save(p)
    pipeline.to_development(project)
    feature = on_branch(project, F1_BRANCH)  # as the feature run does
    runs, checks = scripted_workers(monkeypatch, [(False, ["REQ-1 FAILS: exit 1"]), (True, []), (True, [])])
    assert features.work_tickets(project, threading.Event(), "F1", "Feature F1", feature) == 3
    p = store.load(project)
    a, b = p["tickets"]
    # the second ticket starts only once the first one passed QA; the failed one comes back first
    assert [r[0] for r in runs] == ["builder:TKT-1", "builder:TKT-1", "builder:TKT-2"]
    assert "FAILED QA 1 TIME(S)" not in runs[0][2] and "FAILED QA 1 TIME(S)" in runs[1][2]
    assert "do not start over" in runs[1][2]
    # one branch for the whole feature: every run and every QA check happens on it, no ticket branches
    assert {r[1] for r in runs} == {feature} and [c[1] for c in checks] == [feature] * 3
    assert a["branch"] == b["branch"] == feature
    assert (a["status"], a["priority"], a["reopens"], b["status"]) == ("done", "A", 1, "done")
    finding = next(c for c in a["comments"] if c.get("kind") == "finding")
    assert finding["by"] == "qa" and finding["text"] == "QA (QA of TKT-1): FAIL.\nREQ-1 FAILS: exit 1"
    assert [h["status"] for h in a["history"]] == ["ready", "in_progress", "review", "qa",
                                                   "ready", "in_progress", "review", "qa", "done"]
    ws = store.workspace(project)
    subjects = git(ws, "log", "--format=%s", "development..HEAD").splitlines()
    assert {"TKT-1: failed QA", "TKT-1: passed QA", "TKT-2: passed QA"} <= set(subjects)
    names = git(ws, "branch", "--format=%(refname:short)").split()
    assert not [x for x in subjects if x.startswith("Merge")] and [x for x in names if "/" in x] == [feature]
    assert branches.current_branch(ws) == feature and not on_dev(project, "TKT-2.txt")


def test_a_ticket_keeps_the_gates_it_found_on_its_first_start(project, monkeypatch):
    p = store.load(project)
    p["gates"] = {"tests": {"passed": True, "skipped": False}, "run": {"passed": False, "skipped": False}}
    tickets.add(p, "F1", "first", "story", requirements=["REQ-1"])
    store.save(p)
    pipeline.to_development(project)
    feature = on_branch(project, F1_BRANCH)

    def check(pid, stop_ev, tid, changed):
        p = store.load(pid)
        p["gates"]["run"]["passed"] = True  # a later round changes the gates: the baseline stays
        store.save(p)
        return (bool(tickets.get(p, tid).get("reopens")), ["again"])

    scripted_workers(monkeypatch)
    monkeypatch.setattr(ticket_qa, "check", check)
    features.work_tickets(project, threading.Event(), "F1", "Feature F1", feature)
    t = store.load(project)["tickets"][0]
    assert t["reopens"] == 1 and t["gate_baseline"] == {"tests": True, "run": False}


def test_a_failing_story_sends_its_done_ticket_back_to_its_worker(project, monkeypatch):
    p = store.load(project)
    story = tickets.add(p, "F1", "story 2", "story", requirements=["REQ-2"])
    ticket_thread.comment(p, story["id"], "user", "mind negative numbers")
    tickets.set_status(p, story["id"], "done", "qa")
    store.save(p)
    scripted_verify(monkeypatch, [["REQ-2"], []])
    runs, _ = scripted_workers(monkeypatch)
    pipeline.to_development(project)
    features._rounds(project, threading.Event(), "F1", "Feature F1")
    t = store.load(project)["tickets"]
    assert len(t) == 1 and t[0]["status"] == "done" and t[0]["reopens"] == 1  # no bug ticket
    user, finding, report = t[0]["comments"]
    assert user["text"] == "mind negative numbers"
    assert finding["by"] == "qa" and "Requirement REQ-2 FAILS verification" in finding["text"]
    assert report["text"].startswith("Report: built TKT-1")
    assert runs[0][2].startswith("STORY F1: a (requirements REQ-1, REQ-2)")
    assert "THIS TICKET FAILED QA 1 TIME(S)" in runs[0][2]
    assert "mind negative numbers" not in runs[0][2]  # the worker reads the thread with read_comments
    assert [h["status"] for h in t[0]["history"]][-6:] == ["done", "ready", "in_progress",
                                                           "review", "qa", "done"]


def test_run_builds_features_in_order_on_feature_branches(project, monkeypatch):
    built, verified, pushes, hardened = [], [], [], []
    ws = store.workspace(project)

    def builder(pid, stop_ev, role, instruction, focus=None, ref=None):
        sid = "F0" if "THE PROJECT'S START" in instruction else "F1"
        assert store.workspace(pid) == clones.path(pid, sid)  # each feature works in its own clone
        (store.workspace(pid) / f"{sid}.txt").write_text(sid)
        built.append((role, branches.current_branch(store.workspace(pid))))
        store.git_commit(pid, role)
        return {"ok": True, "result": f"built {sid}"}

    def dev_files():
        return sorted(f for f in git(ws, "ls-tree", "--name-only", "development").split() if f.endswith(".txt"))

    def push(ws_, branch, src="HEAD"):
        assert ws_ == ws  # only main pushes
        pushes.append((branch, src, dev_files()))
        return 0, "ok"

    monkeypatch.setattr(build, "run_builder", builder)
    monkeypatch.setattr(ticket_qa, "check", lambda *a: (True, []))
    monkeypatch.setattr(acceptance, "ensure_checks", lambda *a, **k: None)
    monkeypatch.setattr(base, "run_agent", lambda *a, **k: {"result": "use the plan"})
    monkeypatch.setattr(github, "push", push)
    monkeypatch.setattr(pipeline, "after_features", lambda pid, ev: hardened.append(pid))
    scripted_verify(monkeypatch, [[], []])
    inner = verify.verify
    monkeypatch.setattr(verify, "verify", lambda pid, ev, **kw: verified.append(
        (branches.current_branch(store.workspace(pid)), dev_files())) or inner(pid, ev, **kw))
    p = store.load(project)
    p["repo"].update(url="https://example.invalid/calc.git", auto_push=True)
    store.save(p)
    pipeline.to_development(project)
    features.start(project)
    assert workqueue.wait_idle(20, pid=project)
    p = store.load(project)
    f0, f1 = (s["branch"] for s in p["plan"]["features"])
    assert f0.startswith("loopsmith-ai/feature-0/") and f1.startswith("loopsmith-ai/feature-1/")
    assert [t["branch"] for t in p["tickets"]] == [f0, f1, f1]  # each ticket is built on its feature's branch
    assert built == [("builder:TKT-1", f0), ("builder:TKT-2", f1), ("builder:TKT-3", f1)]  # one after the other
    # each feature is verified on its own branch; development only gets a feature once it has ended
    assert verified == [(f0, []), (f1, ["F0.txt"])]
    assert pushes == [("main", "development", ["F0.txt"]), ("main", "development", ["F0.txt", "F1.txt"])]
    assert [(t["feature"], t["status"]) for t in p["tickets"]] == [("F0", "done"), ("F1", "done"), ("F1", "done")]
    assert [s["status"] for s in p["plan"]["features"]] == ["done", "done"]
    assert p["built"] and p["max_iterations"] == p["iteration"] + config.MAX_ITERATIONS
    assert hardened == [project]  # the last feature started the hardening
    assert branches.current_branch(ws) == "development" and (ws / "F1.txt").exists()
    assert not clones.exists(project, "F0") and not clones.exists(project, "F1")  # thrown away once collected


def test_a_feature_waiting_for_the_user_stays_off_development_and_is_not_pushed(project, monkeypatch):
    monkeypatch.setenv("FEATURE_MAX_ITERATIONS", "1")
    pushes = []
    monkeypatch.setattr(github, "push", lambda *a, **k: pushes.append(a) or (0, "ok"))
    monkeypatch.setattr(acceptance, "ensure_checks", lambda *a, **k: None)
    p = store.load(project)
    p["repo"].update(url="https://example.invalid/calc.git", auto_push=True)
    p["plan"]["features"][0]["status"] = "done"
    store.save(p)
    pipeline.to_development(project)
    ws = store.workspace(project)
    scripted_workers(monkeypatch)
    monkeypatch.setattr(base, "run_agent", lambda *a, **k: {"result": "use the plan"})
    scripted_verify(monkeypatch, [["REQ-2"]])
    assert features.run_feature(project, threading.Event(), "F1") is False
    p = store.load(project)
    feature = p["plan"]["features"][1]
    assert p["halted"] == "F1" and p["status"] == "needs_attention"  # no other feature starts meanwhile
    clone = clones.path(project, "F1")  # the clone stays for the next run
    assert branches.current_branch(clone) == feature["branch"] and (clone / "TKT-1.txt").exists()
    assert branches.current_branch(ws) == "development" and not on_dev(project, "TKT-1.txt") and pushes == []
    pipeline.to_development(project)  # the user continues: the open feature is not merged early
    assert not on_dev(project, "TKT-1.txt")
    actions.skip_feature(project, "F1")  # nor is a skipped one: its clone waits for the day it is reopened
    assert not on_dev(project, "TKT-1.txt") and pushes == [] and (clone / "TKT-1.txt").exists()


def test_a_ticket_whose_worker_does_not_finish_is_retried_then_failed(project, monkeypatch):
    runs = []

    def builder(pid, stop_ev, role, instruction, focus=None, ref=None):
        runs.append(role)
        return {"ok": False, "result": "step limit (60) reached"}

    monkeypatch.setattr(build, "run_builder", builder)
    monkeypatch.setattr(ticket_qa, "check", lambda *a: pytest.fail("an unfinished ticket is not QA'd"))
    monkeypatch.setenv("TASK_MAX_RETRIES", "1")
    monkeypatch.setenv("TICKET_SUPERVISE_AFTER", "0")  # the retry limit alone
    p = store.load(project)
    tickets.add(p, "F1", "hard one", "story", requirements=["REQ-1"])
    store.save(p)
    pipeline.to_development(project)
    features.work_tickets(project, threading.Event(), "F1", "Feature F1", "development")
    t = store.load(project)["tickets"][0]
    assert runs == ["builder:TKT-1"] * 2 and t["status"] == "failed" and t["attempts"] == 2
    assert branches.current_branch(store.workspace(project)) == "development"


def test_a_worker_checkpoint_goes_to_the_thread_and_the_next_run_continues_from_it(project, monkeypatch):
    instructions = []

    def builder(pid, stop_ev, role, instruction, focus=None, ref=None):
        instructions.append(instruction)
        return {"ok": False, "result": "step limit (180) reached", "step_limit": True,
                "checkpoint": f"Next steps:\n{len(instructions)}. go on"}

    monkeypatch.setattr(build, "run_builder", builder)
    monkeypatch.setattr(ticket_qa, "check", lambda *a: pytest.fail("an unfinished ticket is not QA'd"))
    monkeypatch.setenv("TASK_MAX_RETRIES", "1")
    monkeypatch.setenv("TICKET_SUPERVISE_AFTER", "0")  # the retry limit alone
    p = store.load(project)
    tickets.add(p, "F1", "long one", "story", requirements=["REQ-1"])
    store.save(p)
    pipeline.to_development(project)
    features.work_tickets(project, threading.Event(), "F1", "Feature F1", "development")
    assert "CHECKPOINT OF THE LAST RUN" not in instructions[0]
    assert "CHECKPOINT OF THE LAST RUN ON THIS TICKET" in instructions[1] and "1. go on" in instructions[1]
    t = store.load(project)["tickets"][0]
    cps = [c for c in t["comments"] if c.get("kind") == "checkpoint"]
    assert [c["text"] for c in cps] == ["Checkpoint:\nNext steps:\n1. go on", "Checkpoint:\nNext steps:\n2. go on"]
    assert cps[0]["by"] == "builder:TKT-1"


def test_a_stuck_ticket_gets_a_diagnosis_and_runs_to_follow_it_instead_of_failing(project, monkeypatch):
    """With the default limits: one retry, the supervisor after three failures."""
    from app.agents import supervisor
    instructions = []

    def builder(pid, stop_ev, role, instruction, focus=None, ref=None):
        instructions.append(instruction)
        return {"ok": False, "result": "no", "refused": "error: finish refused\ntests: FAIL"}

    monkeypatch.setattr(build, "run_builder", builder)
    monkeypatch.setattr(supervisor.Supervisor, "verdict", lambda self: {
        "cause": "two tests contradict", "category": "tests", "plan": "1. keep the newer one"})
    p = store.load(project)
    tickets.add(p, "F1", "hard one", "story", requirements=["REQ-1"])
    store.save(p)
    pipeline.to_development(project)
    features.work_tickets(project, threading.Event(), "F1", "Feature F1", "development")
    assert len(instructions) == 2 + ticket_failures.DIAGNOSED_RUNS
    assert all("keep the newer one" in i for i in instructions[2:])
    assert store.load(project)["tickets"][0]["status"] == "failed"


def test_a_stuck_ticket_is_diagnosed_and_its_next_worker_follows_the_diagnosis(project, monkeypatch):
    from app.agents import supervisor
    instructions, diagnosed = [], []

    def builder(pid, stop_ev, role, instruction, focus=None, ref=None):
        instructions.append(instruction)
        return {"ok": False, "result": "step limit (180) reached",
                "refused": "error: finish refused\nFAILED tests/test_v.py::test_get - TypeError"}

    def diagnose(self):
        diagnosed.append((self.tid, self.common))
        return {"cause": "two test files contradict", "category": "tests", "plan": "1. remove the duplicate",
                "evidence": "", "question": ""}

    monkeypatch.setattr(build, "run_builder", builder)
    monkeypatch.setattr(supervisor.Supervisor, "verdict", diagnose)
    monkeypatch.setattr(ticket_qa, "check", lambda *a: pytest.fail("an unfinished ticket is not QA'd"))
    monkeypatch.setenv("TASK_MAX_RETRIES", "3")
    monkeypatch.setenv("TICKET_SUPERVISE_AFTER", "3")
    p = store.load(project)
    tickets.add(p, "F1", "stuck one", "story", requirements=["REQ-1"])
    store.save(p)
    pipeline.to_development(project)
    features.work_tickets(project, threading.Event(), "F1", "Feature F1", "development")
    # after the 3rd failed run; what the gate refused last is the failure, not "step limit"
    assert diagnosed == [("TKT-1", ["tests/test_v.py::test_get"])]
    assert all("SUPERVISOR FOUND OUT WHY" not in i for i in instructions[:3])
    assert "SUPERVISOR FOUND OUT WHY" in instructions[3] and "two test files contradict" in instructions[3]
    t = store.load(project)["tickets"][0]
    assert t["status"] == "failed" and len(t["failures"]) == 3 + ticket_failures.DIAGNOSED_RUNS


def test_a_worker_question_leaves_the_ticket_blocked(project, monkeypatch):
    def builder(pid, stop_ev, role, instruction, focus=None, ref=None):
        p = store.load(pid)
        clarify.ask(p, ref[0], ref[1], "Which rounding?", role)
        store.save(p)
        return {"ok": True, "result": "asked", "report": {"summary": "asked"}}

    monkeypatch.setattr(build, "run_builder", builder)
    p = store.load(project)
    tickets.add(p, "F1", "rounding", "story", requirements=["REQ-1"])
    store.save(p)
    pipeline.to_development(project)
    features.work_tickets(project, threading.Event(), "F1", "Feature F1", "development")
    p = store.load(project)
    assert p["tickets"][0]["status"] == "blocked" and p["clarifications"][0]["status"] == "open"


def test_a_failing_feature_stops_the_loop_and_resumes_with_a_fresh_budget(project, monkeypatch):
    monkeypatch.setenv("FEATURE_MAX_ITERATIONS", "2")
    calls = scripted_verify(monkeypatch, [["REQ-2"], ["REQ-2"], ["REQ-2"], []])
    runs, _ = scripted_workers(monkeypatch)
    pipeline.to_development(project)
    features._save_feature(project, "F1", status="active")  # as _run_feature does
    assert features._rounds(project, threading.Event(), "F1", "Feature F1") is False
    p = store.load(project)
    s = p["plan"]["features"][1]
    assert (s["status"], s["rounds"]) == ("active", 2) and p["status"] == "needs_attention"
    assert "Story F1 fails QA after 2 round(s): REQ-2" in p["phase_detail"]
    assert (p["tickets"][0]["status"], p["tickets"][0]["priority"]) == ("ready", "A")  # waits, not FAILED
    assert features._rounds(project, threading.Event(), "F1", "Feature F1") is True  # "continue": 2 more rounds
    s = store.load(project)["plan"]["features"][1]
    assert (s["status"], s["rounds"]) == ("done", 4) and len(calls) == 4 and len(runs) == 3


def test_run_stops_at_a_failing_feature(project, monkeypatch):
    seen, hardened = [], []

    def run_feature(pid, ev, sid):
        seen.append(sid)
        if sid == "F1":
            store.update(pid, halted=sid)  # as run_feature does when the feature waits for the user
            return False
        store.mutate(pid, lambda p: next(f for f in p["plan"]["features"] if f["id"] == sid).update(status="done"))
        return True

    monkeypatch.setattr(features, "run_feature", run_feature)
    monkeypatch.setattr(pipeline, "after_features", lambda pid, ev: hardened.append(pid))
    features.start(project)
    assert workqueue.wait_idle(20, pid=project)
    assert seen == ["F0", "F1"] and hardened == []
    assert not store.load(project).get("built")
    features.start(project)  # the user continues: F1 again
    assert workqueue.wait_idle(20, pid=project)
    assert seen == ["F0", "F1", "F1"]


def test_a_skipped_story_is_neither_delivered_nor_checked(project, monkeypatch):
    store.mutate(project, lambda p: p.update(halted="F1") or p["plan"]["features"][1].update(status="active"))
    with pytest.raises(RuntimeError, match="cannot be skipped"):
        actions.skip_feature(project, "F0")
    actions.skip_feature(project, "F1")
    p = store.load(project)
    assert p["plan"]["features"][1]["status"] == "skipped" and "halted" not in p
    assert feature_plan.delivered(p["plan"]) == set() and [s["id"] for s in feature_plan.pending(p["plan"])] == ["F0"]
    assert "F1: a" in feature_plan.others_work(p["plan"], [])  # a judge knows that it is not there
    with pytest.raises(RuntimeError, match="not an open story"):
        actions.skip_feature(project, "F1")


def test_smoke_failures_do_not_block_features():
    smoke = {"passed": False, "stage": "smoke", "detail": "smoke command failed (exit 22)"}
    out = phases.smoke_not_blocking(smoke)
    assert out["passed"] is True and out["smoke_failed"] and "not blocking during features" in out["detail"]
    start = {"passed": False, "stage": "start", "detail": "the app exited during start-up"}
    assert phases.smoke_not_blocking(start) is start  # the app must still start and get ready


def test_a_skipped_story_is_reopened_and_built_next(project):
    p = store.load(project)
    p["plan"]["features"][1]["status"] = "skipped"
    p["plan"]["features"].append({"id": "F2", "goal": "b", "stories": [], "requirements": [], "status": "active"})
    t = tickets.add(p, "F1", "form", "task")
    for _ in range(3):
        tickets.retry(p, t["id"], "w", "step limit (60) reached", 9, max_failures=3)
    assert t["status"] == "failed"
    p["plan"]["features"][0]["status"] = "done"
    store.save(p)
    actions.reopen_feature(project, "F1")
    p = store.load(project)
    assert [s["status"] for s in p["plan"]["features"]] == ["done", "active", "todo"]
    assert [(t["status"], t["priority"]) for t in p["tickets"]] == [("ready", "A")]
    assert ticket_failures.failures_counted(p["tickets"][0]) == 0  # else the next stumble fails it again
    assert p["decisions"][-1]["text"].startswith("Story F1 reopened")
    with pytest.raises(RuntimeError, match="not a finished story"):
        actions.reopen_feature(project, "F2")


def test_a_done_story_is_reopened_with_what_is_to_change(project):
    store.mutate(project, lambda p: p["plan"]["features"][1].update(status="done"))
    with pytest.raises(ValueError, match="say what is to change"):
        actions.reopen_feature(project, "F1", "  ")
    actions.reopen_feature(project, "F1", "Round the sum\nto two decimals")
    p = store.load(project)
    (t,) = p["tickets"]
    assert p["plan"]["features"][1]["status"] == "active"
    assert (t["title"], t["feature"], t["priority"], t["created_by"]) == ("Round the sum", "F1", "A", "user")
    assert "to two decimals" in t["description"] and "to two decimals" in p["decisions"][-1]["text"]


def test_a_stub_no_step_filled_climbs_again_when_the_user_goes_on(project, monkeypatch):
    monkeypatch.setattr(features, "_launch", lambda pid, sid: None)
    stub = {"state": "unfilled", "step": stub_plan.USER, "story": "F1"}
    plan = {"stubs": {"a.py:x": stub, "a.py:y": {**stub, "story": "F0"}},  # y: an earlier story's, changed by this one
            "aside": {"F2": {"stubs": {"a.py:z": {**stub, "story": "F2"}}, "links": {}}}}
    store.mutate(project, lambda p: p.update(halted="F1", stub_plan=plan))
    features.start(project)
    p = store.load(project)
    assert [s["step"] for s in p["stub_plan"]["stubs"].values()] == [0, 0] and "halted" not in p
    assert p["stub_plan"]["aside"]["F2"]["stubs"]["a.py:z"]["step"] == stub_plan.USER


def test_workers_use_the_task_tools_on_their_ticket(project, monkeypatch):
    monkeypatch.setenv("WORKER_STATUS_MINUTES", "5")
    p = store.load(project)
    t = tickets.add(p, "F1", "a")
    store.save(p)
    tb = builder_agent.Builder(project, "builder:TKT-1", ref=("ticket", t["id"])).toolbox
    assert {"read_task", "read_comments", "write_comment"} <= set(tb.names) and tb.remind is not None
    assert tb.remind() is None  # just started: no status update due yet
    out, _ = tb.execute("write_comment", {"text": "used Decimal as asked"})
    assert out == "comment 1 added to TKT-1"
    assert tb.execute("read_comments", {})[0].endswith("[1] builder:TKT-1: used Decimal as asked")
    assert tb.execute("read_task", {})[0].startswith("TICKET TKT-1 (task, priority B): a")
    tb = builder_agent.Builder(project, "fixer:REQ-1", ref=("story", "REQ-1")).toolbox
    assert not {"read_task", "read_comments", "write_comment"} & set(tb.names) and tb.remind is None


def test_a_ticket_given_to_the_worker_is_built_on_its_feature_branch_and_qa_checked(project, monkeypatch):
    runs, checks = scripted_workers(monkeypatch)
    p = store.load(project)
    t = tickets.add(p, "F1", "x", requirements=["REQ-1"])
    ticket_thread.comment(p, t["id"], "user", "keep it small")
    tickets.hand_over(p, t["id"], "worker-1")
    p["status"], p["plan"]["features"][1]["status"] = "stopped", "done"
    store.save(p)
    pipeline.to_development(project)
    features.work_on(project, threading.Event(), t["id"])
    p = store.load(project)
    branch = F1_BRANCH  # the story is done: merged into development on PASS
    # the user's remark is in the worker's instruction, not only in the thread it may read
    assert [(r[0], r[1], "keep it small" in r[2]) for r in runs] == [("builder:TKT-1", branch, True)]
    assert checks == [("TKT-1", branch)]
    t = p["tickets"][0]
    assert t["branch"] == branch and t["status"] == "done"
    assert t["comments"][-1]["text"] == "Report: built TKT-1\n\nFiles changed:\n- TKT-1.txt"
    assert p["status"] == "stopped"  # the project keeps its status
    ws = store.workspace(project)
    assert branches.current_branch(ws) == "development" and (ws / "TKT-1.txt").exists()


def test_a_ticket_given_to_the_worker_while_its_feature_is_open_stays_on_the_feature_branch(project, monkeypatch):
    runs, checks = scripted_workers(monkeypatch)
    p = store.load(project)
    t = tickets.add(p, "F1", "x", requirements=["REQ-1"])
    tickets.set_status(p, t["id"], "in_progress", "builder")  # handed over (actions.give_to_worker)
    p["plan"]["features"][1]["status"] = "active"
    store.save(p)
    pipeline.to_development(project)
    features.work_on(project, threading.Event(), t["id"])
    ws = store.workspace(project)
    assert runs[0][1] == checks[0][1] == F1_BRANCH
    with store.in_feature(project, "F1"):
        assert on_dev(project, "TKT-1.txt", F1_BRANCH)  # in the feature's clone, which stays
    assert branches.current_branch(ws) == "development" and not (ws / "TKT-1.txt").exists()  # not merged early


def test_hardening_failures_become_priority_a_bugs_for_the_workers(project, monkeypatch):
    runs, _ = scripted_workers(monkeypatch)
    store.mutate(project, lambda p: p["plan"]["features"][1].update(status="done"))
    pipeline.to_development(project)
    results = [{"id": "REQ-1", "passed": True}, {"id": "REQ-2", "passed": False, "check": {"exit": 1, "output": "x"},
                                                  "verdict": None}]
    features.harden_round(project, threading.Event(), results, [], {})
    p = store.load(project)
    bug = p["tickets"][0]
    assert (bug["feature"], bug["key"], bug["priority"], bug["status"]) == ("F1", "REQ-2", "A", "done")
    assert runs[0][1] == bug["branch"] == F1_BRANCH and on_dev(project, "TKT-1.txt")  # passed QA: merged


def test_a_ticket_without_a_qa_verdict_waits_for_the_user_and_costs_no_attempt(project, monkeypatch):
    def check(*a):
        raise ticket_qa.NoVerdict("is it done?")
    monkeypatch.setattr(ticket_qa, "check", check)
    def built(p):
        t = tickets.add(p, "F1", "api")
        tickets.set_status(p, t["id"], "in_progress", "builder")
        return tickets.submit(p, t["id"], "builder")
    t = store.mutate(project, built)
    assert features._qa(project, threading.Event(), t, []) is False
    t = tickets.get(store.load(project), t["id"])
    assert t["status"] == "blocked" and t["waiting_on"] and not t["reopens"]
    assert ticket_failures.failures_counted(t) == 0


def test_a_feature_whose_failed_tickets_requirements_pass_finishes_without_the_user(project, monkeypatch):
    """RecipeManager F2: its tickets ran out of attempts, then REQ-1 and REQ-2 passed; it stopped for the user."""
    calls = scripted_verify(monkeypatch, [[]])
    runs, _ = scripted_workers(monkeypatch)
    p = store.load(project)
    a = tickets.add(p, "F1", "meal plans", requirements=["REQ-1"])
    tickets.give_up(p, a["id"], "qa", "failed 10 times in all")
    store.save(p)
    pipeline.to_development(project)
    with lane(project):
        assert features._rounds(project, threading.Event(), "F1", "Feature F1") is True
    p = store.load(project)
    assert [t["status"] for t in p["tickets"]] == ["done"]
    assert runs == [] and len(calls) == 1
    assert p["plan"]["features"][1]["status"] == "done" and not p.get("halted")
    assert "REQ-1 passes the story's gates" in p["tickets"][0]["comments"][-1]["text"]


def test_a_story_is_designed_then_its_checks_are_locked_then_it_is_filled(project, monkeypatch):
    from app.loop import stubstory
    order = []
    monkeypatch.setattr(stubstory, "applies", lambda p, f: True)
    monkeypatch.setattr(stubstory, "on", lambda p: True)
    monkeypatch.setattr(stubstory, "design", lambda pid, ev, f, label: order.append("design"))
    monkeypatch.setattr(stubstory, "planned", lambda pid, f, label: order.append("code tickets"))
    monkeypatch.setattr(stubstory, "fill", lambda pid, ev, sid, label: order.append("fill"))
    monkeypatch.setattr(acceptance, "ensure_checks", lambda pid, ev, only: order.append("checks"))
    monkeypatch.setattr(features, "_rounds", lambda *a: order.append(("rounds", a[4])) or False)
    assert features._run_feature(project, threading.Event(), "F1") is False
    branch = features.feature_branch(store.load(project)["plan"]["features"][1])
    assert order == ["design", "code tickets", "checks", "fill", ("rounds", branch)]


def test_a_feature_that_ends_writes_done_into_the_files_of_what_passed(project, monkeypatch):
    from app.loop import stubstory
    file = store.workspace(project) / "docs/requirements/a/req-1.md"
    store.mutate(project, lambda p: p["requirements"][0].update(result={"passed": True}))
    order = []
    monkeypatch.setattr(stubstory, "on", lambda p: False)
    monkeypatch.setattr(acceptance, "ensure_checks", lambda pid, ev, only: None)
    monkeypatch.setattr(features, "_rounds", lambda *a: True)
    monkeypatch.setattr(features.delivery, "end_feature",
                        lambda pid, branch, label: order.append(("merged with", "status: done" in file.read_text())))
    assert features._run_feature(project, threading.Event(), "F1") is True
    assert order == [("merged with", True)]  # written before the merge, so development gets it with the feature
    evs, _ = store.read_events(project, 0)
    assert any("Done, as their files now say: a/req-1" in e["text"] for e in evs)




def test_a_run_without_progress_is_the_tickets_failure_with_what_it_found(project, monkeypatch):
    def builder(pid, stop_ev, role, instruction, focus=None, ref=None):
        return {"ok": False, "tool": None, "no_progress": True, "refused": "error: finish refused\ntests: FAIL",
                "result": "no progress: 15 tool steps without a file change or a new test result. Latest test "
                          "result:\nrun_tests: tests: FAIL"}

    monkeypatch.setattr(build, "run_builder", builder)
    monkeypatch.setenv("TASK_MAX_RETRIES", "0")
    monkeypatch.setenv("TICKET_SUPERVISE_AFTER", "0")
    p = store.load(project)
    tickets.add(p, "F1", "old style", "story", requirements=["REQ-1"])
    store.save(p)
    pipeline.to_development(project)
    features.work_tickets(project, threading.Event(), "F1", "Feature F1", "development")
    t = store.load(project)["tickets"][0]
    assert t["failures"][-1]["summary"].startswith("no progress: 15 tool steps")
    assert t["failures"][-1]["keys"] == ["gate:tests"]




def test_a_remark_of_the_user_reaches_the_next_worker_before_the_old_checkpoint(project, monkeypatch):
    """The recipe manager's search ticket: the checkpoints said "implement the imports", so every next run did."""
    instructions = []

    def builder(pid, stop_ev, role, instruction, focus=None, ref=None):
        instructions.append(instruction)
        return {"ok": False, "result": "step limit (180) reached", "step_limit": True,
                "checkpoint": "Next steps:\n1. implement the imports"}

    monkeypatch.setattr(build, "run_builder", builder)
    monkeypatch.setattr(ticket_qa, "check", lambda *a: pytest.fail("an unfinished ticket is not QA'd"))
    monkeypatch.setenv("TASK_MAX_RETRIES", "1")
    monkeypatch.setenv("TICKET_SUPERVISE_AFTER", "0")
    p = store.load(project)
    t = tickets.add(p, "F1", "search", "story", requirements=["REQ-1"])
    ticket_thread.comment(p, t["id"], "builder:TKT-1", "Checkpoint:\nNext steps:\n1. implement the imports",
                    kind="checkpoint")
    ticket_thread.comment(p, t["id"], "user", "search only, the imports are TKT-52's")
    store.save(p)
    pipeline.to_development(project)
    features.work_tickets(project, threading.Event(), "F1", "Feature F1", "development")
    first = instructions[0]
    assert "THE USER REMARKED ON THIS TICKET" in first and "search only, the imports are TKT-52's" in first
    assert "CHECKPOINT OF THE LAST RUN" not in first
    assert "CHECKPOINT OF THE LAST RUN" in instructions[1] and "THE USER REMARKED" not in instructions[1]


def stuck(project):
    """F1 whose ticket for REQ-2 waits for the user's answer: QA sends nothing back while the requirement is still
    being built, and no worker can take it."""
    p = store.load(project)
    t = tickets.add(p, "F1", "build REQ-2", "story", requirements=["REQ-2"])
    clarify.ask(p, "ticket", t["id"], "Which rounding?", "builder")
    store.save(p)
    pipeline.to_development(project)
    features._save_feature(project, "F1", status="active")
    return t["id"]


def test_a_qa_round_that_would_judge_the_same_as_the_failed_one_before_is_not_run(project, monkeypatch):
    monkeypatch.setenv("FEATURE_MAX_ITERATIONS", "6")
    calls = scripted_verify(monkeypatch, [["REQ-2"]] * 6)
    runs, _ = scripted_workers(monkeypatch)
    tid = stuck(project)
    said = []
    emit = store.emit

    def heard(pid, kind, text, **k):
        said.append((kind, text))
        return emit(pid, kind, text, **k)

    monkeypatch.setattr(store, "emit", heard)
    assert features._rounds(project, threading.Event(), "F1", "Feature F1") is False
    p = store.load(project)
    assert len(calls) == 1 and runs == [] and p["plan"]["features"][1]["rounds"] == 1
    assert p["status"] == "needs_attention"
    assert "Story F1 fails QA (REQ-2) and no ticket of it can be worked on" in p["phase_detail"]
    assert f"{tid} waits for your answer" in p["phase_detail"]
    assert "Another round would judge the same code with the same checks" in p["phase_detail"]
    assert [t for k, t in said if k == "warn" and "QA round 2/6 not run" in t]
    assert features._rounds(project, threading.Event(), "F1", "Feature F1") is False  # "continue": QA looks once
    assert len(calls) == 2 and store.load(project)["plan"]["features"][1]["rounds"] == 2


def test_a_round_is_run_again_when_a_check_or_the_code_changed(project, monkeypatch):
    monkeypatch.setenv("FEATURE_MAX_ITERATIONS", "3")
    scripted_workers(monkeypatch)
    stuck(project)
    calls = []

    def verify_and(change):
        def fake(pid, stop_ev, scope=None, smoke_blocks=True, label=""):
            calls.append(label)
            change(len(calls))
            return [{"id": r, "passed": r != "REQ-2", "check": None, "verdict": None} for r in sorted(scope)], {}
        return fake

    def new_check(n):  # the Verifier revised the check on the way back (a dispute)
        acceptance.set_req(project, "REQ-2", check={"command": f"bash REQ-2.sh  # revision {n}"})
    monkeypatch.setattr(verify, "verify", verify_and(new_check))
    assert features._rounds(project, threading.Event(), "F1", "Feature F1") is False
    assert calls == ["F1 r1", "F1 r2", "F1 r3"] and "fails QA after 3 round(s)" in store.load(project)["phase_detail"]

    calls.clear()

    def new_code(n):  # a feature finished meanwhile was merged in
        (store.workspace(project) / f"merged_{n}.py").write_text("x = 1\n")
    monkeypatch.setattr(verify, "verify", verify_and(new_code))
    features._rounds(project, threading.Event(), "F1", "Feature F1")
    assert len(calls) == 3


def test_the_round_in_which_a_failing_check_is_first_reviewed_is_always_run(project, monkeypatch):
    """A check fails for the first time: no review yet (verify._judge), and the failure sends its last owner to
    FAILED. Nothing can be worked on and the code is the same, but the next round is not the same round: only in
    it the reviewer is asked, and only the reviewer can say that the check is wrong."""
    monkeypatch.setenv("FEATURE_MAX_ITERATIONS", "4")
    scripted_workers(monkeypatch)
    p = store.load(project)
    leaf = tickets.add(p, "F1", "build REQ-2", "story", requirements=["REQ-2"])
    leaf.update(status="done", qa_fails=3)  # one more QA failure and it is FAILED
    store.save(p)
    pipeline.to_development(project)
    features._save_feature(project, "F1", status="active")
    calls, disputes = [], []

    def fake_verify(pid, stop_ev, scope=None, smoke_blocks=True, label=""):
        calls.append(label)
        out = []
        for rid in sorted(scope):
            req = next(r for r in store.load(pid)["requirements"] if r["id"] == rid)
            if rid != "REQ-2" or req["check"]["command"].endswith("# revised"):
                out.append({"id": rid, "passed": True, "check": {"exit": 0, "passed": True, "output": "ok"},
                            "verdict": None})
                continue
            streak = req.get("fail_streak", 0) + 1
            acceptance.set_req(pid, rid, fail_streak=streak)
            verdict = None if streak < 2 else {"passed": False, "check_is_wrong": True, "evidence": "check is wrong"}
            out.append({"id": rid, "passed": False, "check": {"exit": 1, "passed": False, "output": "boom"},
                        "verdict": verdict, "outcome": "FAIL"})
        return out, {}

    def fake_disputes(pid, stop_ev, ds):
        disputes.append(ds)
        for d in ds:
            acceptance.set_req(pid, d["req_id"], check={"command": "bash REQ-2.sh # revised"}, fail_streak=0)

    monkeypatch.setattr(verify, "verify", fake_verify)
    monkeypatch.setattr(acceptance, "resolve_disputes", fake_disputes)
    monkeypatch.setattr(features.attack, "check", lambda pid, ev: [])
    features._rounds(project, threading.Event(), "F1", "Feature F1")
    assert calls[:2] == ["F1 r1", "F1 r2"] and disputes


def test_what_a_round_judges_includes_whether_it_reviews_and_where_the_tickets_stand(project):
    p = store.load(project)
    t = tickets.add(p, "F1", "build REQ-2", "story", requirements=["REQ-2"])
    store.save(p)
    first = features._judged(project, store.load(project), {"REQ-2"}, "F1")
    assert first and first == features._judged(project, store.load(project), {"REQ-2"}, "F1")
    acceptance.set_req(project, "REQ-2", fail_streak=1)
    second = features._judged(project, store.load(project), {"REQ-2"}, "F1")
    acceptance.set_req(project, "REQ-2", fail_streak=2)  # reviewed from the second failure on: the same round
    assert second != first and second == features._judged(project, store.load(project), {"REQ-2"}, "F1")
    store.mutate(project, lambda p: tickets.get(p, t["id"]).update(status="failed"))
    assert features._judged(project, store.load(project), {"REQ-2"}, "F1") != second


DRAFT = "docs/requirements/a/req-1.md"


def test_a_story_that_is_a_draft_again_stops_and_the_ones_after_it_go_on(project, monkeypatch):
    p = store.load(project)
    for _ in range(2):
        tickets.add(p, "F1", "x", requirements=["REQ-1"])
    p["plan"]["features"][0]["status"] = "done"
    store.save(p)
    pipeline.to_development(project)
    ws = store.workspace(project)
    runs, _ = scripted_workers(monkeypatch)
    worked = build.run_builder

    def builder(*a, **k):  # the user takes a requirement back while the first ticket is built
        (ws / DRAFT).write_text((ws / DRAFT).read_text().replace("status: agreed", "status: draft"))
        return worked(*a, **k)
    monkeypatch.setattr(build, "run_builder", builder)
    monkeypatch.setattr(features.acceptance, "ensure_checks", lambda *a, **k: None)
    monkeypatch.setattr(features.stubstory, "applies", lambda *a: False)
    assert features.run_feature(project, threading.Event(), "F1") is False
    p = store.load(project)
    assert len(runs) == 1 and p["halted"] == "F1" and "is a draft again" in p["phase_detail"]
    assert features._buildable(project, p["plan"]) == []  # continuing goes on without it
    (ws / DRAFT).write_text((ws / DRAFT).read_text().replace("status: draft", "status: agreed"))
    assert [f["id"] for f in features._buildable(project, p["plan"])] == ["F1"]


def test_a_story_is_designed_anew(project, monkeypatch):
    pipeline.to_development(project)
    p = store.load(project)
    branch = branches.feature_branch(1, "a")
    clone = clones.ensure(project, "F1", branch)
    (clone / "half.py").write_text("x = 1\n")
    old, new = tickets.add(p, "F1", "built", key="build:REQ-1"), tickets.add(p, "F1", "open")
    old["status"] = "done"
    check = ".loopsmith/acceptance/test_add.py"
    for d in (clones.checks_dir(project), store.workspace(project) / clones.CHECKS):
        d.mkdir(parents=True, exist_ok=True)
        (d / "test_add.py").write_text("def test_add(): ...\n")
    stub = {"story": "F1", "state": "filled", "check": f"python -m pytest {check}", "calls": [], "signature": ""}
    p["stub_plan"] = {"stubs": {"calc.py:add": stub}, "links": {"calc.py:add": ["REQ-1"]}, "calls": {}}
    p["requirements"][0]["check"] = {"command": "x"}
    p["plan"]["features"][1].update(status="active", designed=True, branch=branch, rounds=2)
    p["halted"] = "F1"
    store.save(p)
    actions.restart_feature(project, "F1")
    p = store.load(project)
    f = p["plan"]["features"][1]
    assert (f["status"], f["designed"], f["rounds"], f["requirements"]) == ("todo", False, 0, REQS)
    assert "halted" not in p
    assert [(t["status"], t["key"]) for t in p["tickets"]] == [("cancelled", ""), ("cancelled", "")] and new["id"]
    assert p["stub_plan"]["stubs"] == {} and p["stub_plan"]["links"] == {} and p["requirements"][0]["check"] is None
    assert not clones.exists(project, "F1") and not branches.exists(store.workspace(project), branch)
    assert not (clones.checks_dir(project) / "test_add.py").exists()
    store.mutate(project, lambda p: p["plan"]["features"][1].update(status="done"))
    with pytest.raises(RuntimeError, match="reopen it"):
        actions.restart_feature(project, "F1")
