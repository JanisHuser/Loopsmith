import re
import threading
from contextlib import contextmanager

import pytest

from app.workspace import branches
from app.core import config, store
from app.loop import pipeline, features
from app.project import feature_plan
from app.loop import acceptance
from app.loop import actions
from app.loop import build
from app.agents import builder as builder_agent
from app.loop import ticket_qa
from app.project import ticket_failures, ticket_thread, tickets
from app.agents import base
from app.loop import verify
from app.workspace import clones, github
from app.loop import runner, workqueue

from ..gitrepo import git

REQS = ["REQ-1", "REQ-2", "REQ-3", "REQ-4"]


def plan(**kw):
    return {"stack": "py", "contract": "c", "tasks": kw.get("tasks", []), "features": kw.get("features")}


# --------------------------------------------------------------------------- driver (pipeline calls scripted)
@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("featurey", "test")
    p["requirements"] = [{"id": r, "title": r, "description": "", "acceptance_criteria": [],
                          "verification": "automated", "priority": "must",
                          "check": {"command": f"bash {r}.sh"}} for r in REQS[:2]]
    p["plan"] = plan(features=[{"id": "F1", "goal": "a", "requirements": ["REQ-1", "REQ-2"]}])
    feature_plan.normalize(p["plan"], REQS[:2])
    store.save(p)
    return p["id"]


def scripted_verify(monkeypatch, rounds):
    """Each feature-wide verify call pops the next list of failing requirement ids."""
    calls = []

    def fake_verify(pid, stop_ev, scope=None, smoke_blocks=True, label="", later=None, review=True):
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

    def builder(pid, stop_ev, role, instruction, focus=None, squash=None, ref=None):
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
    assert (s["status"], s["rounds"], s["carried"]) == ("done", 2, [])
    assert calls == [{"REQ-1", "REQ-2"}] * 2
    bug = p["tickets"][0]  # QA filed a priority-A bug for REQ-2; a worker built it and ticket QA passed it
    assert (bug["type"], bug["key"], bug["status"], bug["created_by"], bug["priority"]) == (
        "bug", "REQ-2", "done", "qa", "A")
    assert [c.get("kind") for c in bug["comments"]] == ["finding", "report"]
    assert "Requirement REQ-2 FAILS verification" in bug["comments"][0]["text"]
    assert [r[0] for r in runs] == ["builder:TKT-1"] and checks == [("TKT-1", F1_BRANCH)]
    assert bug["branch"] == F1_BRANCH
    assert not on_dev(project, "TKT-1.txt")  # development gets it when the feature ends


def test_a_feature_with_a_failed_ticket_waits_for_the_user_and_so_do_the_features_built_on_it(project, monkeypatch):
    """TKT-15: the requirements passed, its ticket was FAILED, and the features after it started all the same."""
    scripted_verify(monkeypatch, [[], []])
    runs, _ = scripted_workers(monkeypatch)
    launched = []
    monkeypatch.setattr(features, "_launch", lambda pid, sid: launched.append(sid))
    p = store.load(project)
    first = p["plan"]["features"]
    first[0]["status"] = "done"
    first.append({**first[1], "id": "F2", "goal": "b", "requirements": ["REQ-2"], "after": ["F1"]})
    first[1]["requirements"] = ["REQ-1"]
    a = tickets.add(p, "F1", "import")
    b = tickets.add(p, "F1", "uses import", depends_on=[a["id"]])
    tickets.give_up(p, a["id"], "scrum-master", "failed 8 times in all")
    store.save(p)
    pipeline.to_development(project)
    assert features.run_feature(project, threading.Event(), "F1") is False
    p = store.load(project)
    assert (p["plan"]["features"][1]["status"], p["halted"], p["status"]) == ("active", "F1", "needs_attention")
    assert a["id"] in p["phase_detail"] and b["id"] in p["phase_detail"]
    assert [t["status"] for t in p["tickets"]] == ["failed", "blocked"] and runs == []
    assert features.schedule(project) == [] and launched == []

    features.start(project)  # the user continues: the ticket is built again, F2 still waits
    assert launched == ["F1"]
    t = tickets.get(store.load(project), a["id"])
    assert (t["status"], t["priority"], ticket_failures.failures_counted(t)) == ("ready", "A", 0)
    assert features.run_feature(project, threading.Event(), "F1") is True
    assert [r[0] for r in runs] == [f"builder:{a['id']}", f"builder:{b['id']}"]
    assert store.load(project)["plan"]["features"][1]["status"] == "done"
    assert features.schedule(project) == ["F2"]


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


def test_with_carry_over_a_feature_with_failed_tickets_is_finished_with_open_work(project, monkeypatch):
    monkeypatch.setenv("FEATURE_ON_FAIL", "carry_over")
    scripted_verify(monkeypatch, [[]])
    scripted_workers(monkeypatch)
    p = store.load(project)
    a = tickets.add(p, "F1", "never finished")
    for _ in range(9):
        tickets.retry(p, a["id"], "w", "step limit (60) reached", 3)
    store.save(p)
    pipeline.to_development(project)
    with lane(project):
        assert features._rounds(project, threading.Event(), "F1", "Feature F1") is True
    s = store.load(project)["plan"]["features"][1]
    assert (s["status"], s["carried"]) == ("carried", [a["id"]])


def test_after_a_tickets_qa_the_lane_is_back_at_its_tickets(project, monkeypatch):
    """Ticket QA ends on its own "review" step; the lane map would read that as the feature's Review and skip Gates."""
    steps = []
    scripted_workers(monkeypatch)
    qa = ticket_qa.check

    def check(pid, stop_ev, tid, changed):
        runner.step(pid, "review", f"QA: reviewing {tid} against its ticket")
        return qa(pid, stop_ev, tid, changed)
    monkeypatch.setattr(ticket_qa, "check", check)

    def fake_verify(pid, stop_ev, scope=None, smoke_blocks=True, label="", later=None, review=True):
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


def test_feature_carries_over_after_its_budget(project, monkeypatch):
    monkeypatch.setenv("FEATURE_ON_FAIL", "carry_over")
    monkeypatch.setenv("FEATURE_MAX_ITERATIONS", "2")
    monkeypatch.setenv("TICKET_QA_MAX_FAILS", "1")
    scripted_verify(monkeypatch, [["REQ-2"], ["REQ-2"]])
    runs, _ = scripted_workers(monkeypatch, [(False, ["still wrong"]), (False, ["still wrong"])])
    pipeline.to_development(project)
    with lane(project):
        features._rounds(project, threading.Event(), "F1", "Feature F1")
    p = store.load(project)
    s = p["plan"]["features"][1]
    assert (s["status"], s["carried"]) == ("carried", ["REQ-2"]) and len(runs) == 2
    # failed after its 2nd QA failure; round 2 adds its finding to the thread but does not fail it again
    assert [(t["key"], t["status"], t["qa_fails"]) for t in p["tickets"]] == [("REQ-2", "failed", 2)]
    assert p["tickets"][0]["comments"][-1]["text"].startswith("QA (F1 QA round 2): still FAILS.")
    assert not on_dev(project, "TKT-1.txt")  # never passed QA: never merged


def test_a_ticket_failing_qa_goes_back_with_priority_a_and_is_fixed_on_the_feature_branch(project, monkeypatch):
    p = store.load(project)
    first = tickets.add(p, "F1", "first", "story", requirements=["REQ-1"])
    tickets.add(p, "F1", "second", "story", requirements=["REQ-2"], depends_on=[first["id"]])
    store.save(p)
    pipeline.to_development(project)
    feature = build.enter(project, F1_BRANCH)  # as the feature run does
    runs, checks = scripted_workers(monkeypatch, [(False, ["REQ-1 FAILS: exit 1"]), (True, []), (True, [])])
    assert features.work_tickets(project, threading.Event(), "F1", "Feature F1", feature) == 3
    p = store.load(project)
    a, b = p["tickets"]
    # the dependent ticket starts only once the first one passed QA; the failed one comes back first
    assert [r[0] for r in runs] == ["builder:TKT-1", "builder:TKT-1", "builder:TKT-2"]
    assert "FAILED QA 1 TIME(S)" not in runs[0][2] and "FAILED QA 1 TIME(S)" in runs[1][2]
    assert "do not start over" in runs[1][2]
    # one branch for the whole feature: every run and every QA check happens on it, no ticket branches
    assert {r[1] for r in runs} == {feature} and [c[1] for c in checks] == [feature] * 3
    assert a["branch"] == b["branch"] == feature
    assert (a["status"], a["priority"], a["reopens"], b["status"]) == ("done", "A", 1, "done")
    finding = next(c for c in a["comments"] if c.get("kind") == "finding")
    assert finding["by"] == "qa" and finding["text"] == "QA (QA of TKT-1): FAIL.\nREQ-1 FAILS: exit 1"
    assert [h["status"] for h in a["history"]] == ["backlog", "ready", "assigned", "in_progress", "review", "qa",
                                                   "backlog", "ready", "assigned", "in_progress", "review", "qa",
                                                   "done"]
    ws = store.workspace(project)
    subjects = git(ws, "log", "--format=%s", "development..HEAD").splitlines()
    assert {"TKT-1: failed QA", "TKT-1: passed QA", "TKT-2: passed QA"} <= set(subjects)
    names = git(ws, "branch", "--format=%(refname:short)").split()
    assert not [x for x in subjects if x.startswith("Merge")] and not [x for x in names if branches.is_ticket(x)]
    assert branches.current_branch(ws) == feature and not on_dev(project, "TKT-2.txt")


def test_a_ticket_keeps_the_gates_it_found_on_its_first_start(project, monkeypatch):
    p = store.load(project)
    p["gates"] = {"tests": {"passed": True, "skipped": False}, "run": {"passed": False, "skipped": False}}
    tickets.add(p, "F1", "first", "story", requirements=["REQ-1"])
    store.save(p)
    pipeline.to_development(project)
    feature = build.enter(project, F1_BRANCH)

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


def test_a_ticket_from_before_brings_its_own_branch_onto_the_feature_branch(project, monkeypatch):
    p = store.load(project)
    t = tickets.add(p, "F1", "first", "story", requirements=["REQ-1"])
    tickets.set_branch(p, t["id"], "loopsmith-ai/ticket-1/first")
    store.save(p)
    pipeline.to_development(project)
    ws = store.workspace(project)
    feature = build.enter(project, F1_BRANCH)
    branches.start(ws, "loopsmith-ai/ticket-1/first", feature)  # work an older Loopsmith left on a ticket branch
    (ws / "old.txt").write_text("half done")
    store.git_commit(project, "builder:TKT-1 (stopped)")
    branches.switch(ws, feature)
    runs, _ = scripted_workers(monkeypatch)
    features.work_tickets(project, threading.Event(), "F1", "Feature F1", feature)
    assert runs[0][1] == feature and (ws / "old.txt").exists()
    assert store.load(project)["tickets"][0]["branch"] == feature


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
    assert runs[0][2].startswith("FEATURE F1 of 1: a") and "THIS TICKET FAILED QA 1 TIME(S)" in runs[0][2]
    assert "mind negative numbers" not in runs[0][2]  # the worker reads the thread with read_comments
    assert [h["status"] for h in t[0]["history"]][-8:] == ["done", "backlog", "ready", "assigned", "in_progress",
                                                           "review", "qa", "done"]


def test_run_builds_features_in_order_on_feature_branches(project, monkeypatch):
    built, verified, pushes, hardened = [], [], [], []
    ws = store.workspace(project)

    def builder(pid, stop_ev, role, instruction, focus=None, squash=None, ref=None):
        sid = "F0" if "ARCHITECTURE" in instruction else "F1"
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
    assert [t["branch"] for t in p["tickets"]] == [f0, f1]  # each ticket is built on its feature's branch
    assert built == [("builder:TKT-1", f0), ("builder:TKT-2", f1)]  # F1 builds on F0: it waits for it
    # each feature is verified on its own branch; development only gets a feature once it has ended
    assert verified == [(f0, []), (f1, ["F0.txt"])]
    assert pushes == [("main", "development", ["F0.txt"]), ("main", "development", ["F0.txt", "F1.txt"])]
    assert [(t["feature"], t["status"]) for t in p["tickets"]] == [("F0", "done"), ("F1", "done")]
    assert [s["status"] for s in p["plan"]["features"]] == ["done", "done"]
    assert p["built"] and p["max_iterations"] == p["iteration"] + config.MAX_ITERATIONS
    assert hardened == [project]  # the last feature started the hardening
    assert branches.current_branch(ws) == "development" and (ws / "F1.txt").exists()
    assert not clones.exists(project, "F0") and not clones.exists(project, "F1")  # thrown away once collected


def test_independent_features_run_side_by_side(project, monkeypatch):
    p = store.load(project)
    p["requirements"] += [{"id": "REQ-3", "title": "REQ-3", "description": "", "acceptance_criteria": [],
                           "verification": "automated", "priority": "must"}]
    p["plan"]["features"].append({"id": "F2", "goal": "b", "stories": [], "requirements": ["REQ-3"],
                                  "status": "todo", "rounds": 0, "carried": [], "after": []})
    p["plan"]["features"][0]["status"] = "done"
    store.save(p)
    monkeypatch.setattr(config, "WORKERS", 3, raising=False)
    both, release, seen = threading.Barrier(2, timeout=10), threading.Event(), []

    def run_feature(pid, ev, sid):
        seen.append(sid)
        both.wait()  # F1 and F2 are running at the same time, or this times out
        release.wait(10)
        return False  # waiting for the user: nothing new starts

    monkeypatch.setattr(features, "run_feature", run_feature)
    pipeline.to_development(project)
    features.start(project)
    deadline = threading.Event()
    while runner.lanes_running(project) != {"F1", "F2"} and not deadline.wait(0.02):
        pass
    assert runner.lanes_running(project) == {"F1", "F2"}
    release.set()
    assert workqueue.wait_idle(20, pid=project)
    assert sorted(seen) == ["F1", "F2"]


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
    actions.skip_feature(project, "F1")  # ...but a skipped feature ends, like a carry-over
    assert branches.current_branch(ws) == "development" and (ws / "TKT-1.txt").exists() and len(pushes) == 1
    assert not clones.exists(project, "F1")


def test_a_ticket_whose_worker_does_not_finish_is_retried_then_failed(project, monkeypatch):
    runs = []

    def builder(pid, stop_ev, role, instruction, focus=None, squash=None, ref=None):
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

    def builder(pid, stop_ev, role, instruction, focus=None, squash=None, ref=None):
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

    def builder(pid, stop_ev, role, instruction, focus=None, squash=None, ref=None):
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
    assert len(instructions) == 2 + tickets.DIAGNOSED_RUNS
    assert all("keep the newer one" in i for i in instructions[2:])
    assert store.load(project)["tickets"][0]["status"] == "failed"


def test_a_stuck_ticket_is_diagnosed_and_its_next_worker_follows_the_diagnosis(project, monkeypatch):
    from app.agents import supervisor
    instructions, diagnosed = [], []

    def builder(pid, stop_ev, role, instruction, focus=None, squash=None, ref=None):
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
    assert t["status"] == "failed" and len(t["failures"]) == 3 + tickets.DIAGNOSED_RUNS


def test_a_worker_question_leaves_the_ticket_blocked(project, monkeypatch):
    from app.project import clarify

    def builder(pid, stop_ev, role, instruction, focus=None, squash=None, ref=None):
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
    assert "Feature F1 fails QA after 2 round(s): REQ-2" in p["phase_detail"]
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


def test_skip_feature_carries_it_over(project, monkeypatch):
    p = store.load(project)
    p["plan"]["features"][1]["status"] = "active"
    store.save(p)
    actions.skip_feature(project, "F1")
    s = store.load(project)["plan"]["features"][1]
    assert s["status"] == "carried" and s["carried"] == ["REQ-1", "REQ-2"]
    with pytest.raises(RuntimeError, match="not an open feature"):
        actions.skip_feature(project, "F1")


def test_smoke_failures_do_not_block_features():
    smoke = {"passed": False, "stage": "smoke", "detail": "smoke command failed (exit 22)"}
    out = verify.smoke_not_blocking(smoke)
    assert out["passed"] is True and out["smoke_failed"] and "not blocking during features" in out["detail"]
    start = {"passed": False, "stage": "start", "detail": "the app exited during start-up"}
    assert verify.smoke_not_blocking(start) is start  # the app must still start and get ready


def test_reopen_a_carried_feature(project, monkeypatch):
    p = store.load(project)
    p["plan"]["features"][0]["status"] = "carried"
    p["plan"]["features"][1]["status"] = "active"
    story = tickets.add(p, "F0", "skeleton", "task")
    bug = tickets.add(p, "F0", "run gate fails", "bug")
    for t in (story, bug):
        for _ in range(3):
            tickets.retry(p, t["id"], "w", "step limit (60) reached", 9, max_failures=3)
        assert t["status"] == "failed"
    store.save(p)
    actions.reopen_feature(project, "F0")
    p = store.load(project)
    assert [s["status"] for s in p["plan"]["features"]] == ["active", "todo"]
    assert [(t["status"], t["priority"]) for t in p["tickets"]] == [("ready", "A"), ("ready", "A")]
    assert [ticket_failures.failures_counted(t) for t in p["tickets"]] == [0, 0]  # else the next stumble fails them again
    assert p["decisions"][-1]["text"].startswith("Feature F0 reopened")
    with pytest.raises(RuntimeError, match="not a finished feature"):
        actions.reopen_feature(project, "F1")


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
    p["status"] = "stopped"
    store.save(p)
    pipeline.to_development(project)
    features.work_on(project, threading.Event(), t["id"])
    p = store.load(project)
    branch = F1_BRANCH  # the feature has not started (or has ended): merged into development on PASS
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
    tickets.set_status(p, t["id"], "assigned", "builder")  # handed over (actions.give_to_worker)
    p["plan"]["features"][1]["status"] = "active"
    store.save(p)
    pipeline.to_development(project)
    features.work_on(project, threading.Event(), t["id"])
    ws = store.workspace(project)
    assert runs[0][1] == checks[0][1] == F1_BRANCH
    with store.in_feature(project, "F1"):
        assert on_dev(project, "TKT-1.txt", F1_BRANCH)  # in the feature's clone, which stays
    assert branches.current_branch(ws) == "development" and not (ws / "TKT-1.txt").exists()  # not merged early


def test_a_leaf_given_to_the_worker_runs_in_its_own_clone(project, monkeypatch):
    """TKT-11 was given while the lane was not running yet: it ran in the feature's clone, without its own work."""
    from app.loop import leafwork
    from app.workspace import leafclones
    runs, _ = scripted_workers(monkeypatch)
    jobs = []
    monkeypatch.setattr(leafwork, "job", lambda pid, ev, sid, tid, label, branch: jobs.append((sid, tid, branch)))
    p = store.load(project)
    t = tickets.add(p, "F1", "x", requirements=["REQ-1"])
    tickets.set_status(p, t["id"], "assigned", "builder")
    p["plan"]["features"][1]["status"] = "active"
    store.save(p)
    pipeline.to_development(project)
    monkeypatch.setattr(leafclones, "exists", lambda pid, sid, tid: tid == t["id"])
    features.work_on(project, threading.Event(), t["id"])
    assert jobs == [("F1", t["id"], F1_BRANCH)] and runs == []  # not in the feature's clone
    monkeypatch.setattr(leafclones, "exists", lambda pid, sid, tid: False)
    features.work_on(project, threading.Event(), t["id"])
    assert len(jobs) == 1 and runs  # no clone of its own: in the feature's clone, as before


def test_hardening_failures_become_priority_a_bugs_for_the_workers(project, monkeypatch):
    runs, _ = scripted_workers(monkeypatch)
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
        tickets.set_status(p, t["id"], "assigned", "builder")
        return tickets.submit(p, t["id"], "builder")
    t = store.mutate(project, built)
    assert features._qa(project, threading.Event(), t, []) is False
    t = tickets.get(store.load(project), t["id"])
    assert t["status"] == "blocked" and t["waiting_on"] and ticket_failures.failures_counted(t) == 0 and not t["reopens"]


def test_a_feature_is_planned_before_its_checks_are_written_and_built(project, monkeypatch):
    order = []
    monkeypatch.setattr(features, "_plan", lambda *a: order.append("plan") or "loopsmith-ai/feature-1")
    monkeypatch.setattr(acceptance, "ensure_checks", lambda pid, ev, only: order.append(("checks", sorted(only))))
    monkeypatch.setattr(features, "_rounds", lambda *a: order.append("tickets") or False)
    assert features._run_feature(project, threading.Event(), "F1") is False
    assert order == ["plan", ("checks", ["REQ-1", "REQ-2"]), "tickets"]


def test_a_feature_whose_failed_tickets_requirements_pass_finishes_without_the_user(project, monkeypatch):
    """RecipeManager F2: its tickets ran out of attempts, then REQ-1 and REQ-2 passed; it stopped for the user."""
    calls = scripted_verify(monkeypatch, [[], []])  # the second round verifies the ticket it no longer blocks
    runs, _ = scripted_workers(monkeypatch)
    p = store.load(project)
    a = tickets.add(p, "F1", "meal plans", requirements=["REQ-1"])
    b = tickets.add(p, "F1", "uses meal plans", depends_on=[a["id"]])
    tickets.give_up(p, a["id"], "scrum-master", "failed 10 times in all")
    store.save(p)
    pipeline.to_development(project)
    with lane(project):
        assert features._rounds(project, threading.Event(), "F1", "Feature F1") is True
    p = store.load(project)
    assert [t["status"] for t in p["tickets"]] == ["done", "done"]  # the one it blocked was built meanwhile
    assert [r[0] for r in runs] == [f"builder:{b['id']}"] and len(calls) == 2
    assert p["plan"]["features"][1]["status"] == "done" and not p.get("halted")
    assert "REQ-1 passes the feature's verification" in p["tickets"][0]["comments"][-1]["text"]


def test_a_story_built_from_stubs_is_designed_and_filled_instead_of_planned(project, monkeypatch):
    from app.loop import stubstory
    order = []
    monkeypatch.setattr(stubstory, "applies", lambda p, f: True)
    monkeypatch.setattr(stubstory, "on", lambda p: True)
    monkeypatch.setattr(stubstory, "design", lambda pid, ev, f, label: order.append("design"))
    monkeypatch.setattr(stubstory, "planned", lambda pid, f, label: order.append("code tickets"))
    monkeypatch.setattr(stubstory, "fill", lambda pid, ev, sid, label: order.append("fill"))
    monkeypatch.setattr(features, "_plan", lambda *a: order.append("plan"))
    monkeypatch.setattr(acceptance, "ensure_checks", lambda pid, ev, only: order.append("checks"))
    monkeypatch.setattr(features, "_rounds", lambda *a: order.append(("rounds", a[4])) or False)
    assert features._run_feature(project, threading.Event(), "F1") is False
    branch = features.feature_branch(store.load(project)["plan"]["features"][1])
    assert order == ["design", "code tickets", "checks", "fill", ("rounds", branch)]  # and no planner


def test_a_feature_that_ends_writes_done_into_the_files_of_what_passed(project, monkeypatch):
    from app.loop import stubstory
    ws = store.workspace(project)
    (ws / "docs/requirements/add-in-the-shell").mkdir(parents=True)
    file = ws / "docs/requirements/add-in-the-shell/add-two-numbers.md"
    file.write_text("---\ntitle: Add two numbers\nstatus: agreed\n---\nIt adds.\n\n## Examples\n- 2 3 → 5\n")

    def change(p):
        p["requirements"][0].update(file="add-in-the-shell/add-two-numbers", result={"passed": True})
    store.mutate(project, change)
    order = []
    monkeypatch.setattr(stubstory, "on", lambda p: False)
    monkeypatch.setattr(features, "_plan", lambda *a: "branch")
    monkeypatch.setattr(acceptance, "ensure_checks", lambda pid, ev, only: None)
    monkeypatch.setattr(features, "_rounds", lambda *a: True)
    monkeypatch.setattr(features, "plan_ahead", lambda *a: None)
    monkeypatch.setattr(features.delivery, "end_feature",
                        lambda pid, branch, label: order.append(("merged with", "status: done" in file.read_text())))
    assert features._run_feature(project, threading.Event(), "F1") is True
    assert order == [("merged with", True)]  # written before the merge, so development gets it with the feature
    evs, _ = store.read_events(project, 0)
    assert any("Done, as their files now say: add-in-the-shell/add-two-numbers" in e["text"] for e in evs)


# --------------------------------------------------------------------------- the escalation ladder of a spec'd leaf
def spec_leaf(pid: str) -> None:
    p = store.load(pid)
    t = tickets.add(p, "F1", "add()", "task", requirements=["REQ-1"])
    t["files"] = ["calc.py"]  # a spec'd leaf names its files
    store.save(p)
    pipeline.to_development(pid)


def test_a_spec_leaf_climbs_the_ladder_and_no_retry_limit_ends_it_before(project, monkeypatch):
    from app.agents import supervisor
    runs, instructions, diagnosed = [], [], []

    def builder(pid, stop_ev, role, instruction, focus=None, squash=None, ref=None):
        runs.append(role)
        instructions.append(instruction)
        return {"ok": False, "result": "no", "refused": f"error: finish refused\nFAILED tests/t.py::test_{len(runs)}"}

    def diagnose(self):
        diagnosed.append((self.tid, len(runs)))
        return {"cause": "add() returns a string", "category": "code", "plan": "1. return an int"}

    monkeypatch.setattr(build, "run_builder", builder)
    monkeypatch.setattr(supervisor.Supervisor, "verdict", diagnose)
    monkeypatch.setattr(ticket_qa, "check", lambda *a: pytest.fail("an unfinished ticket is not QA'd"))
    monkeypatch.setenv("TASK_MAX_RETRIES", "1")
    monkeypatch.setenv("TICKET_MAX_FAILURES", "2")
    spec_leaf(project)
    features.work_tickets(project, threading.Event(), "F1", "Feature F1", "development")
    assert runs == ["leaf:TKT-1", "leaf:TKT-1", "builder:TKT-1", "builder:TKT-1"]
    assert diagnosed == [("TKT-1", 3)]  # once, after the builder model failed too
    assert "THE LAST RUN ON THIS TICKET FAILED" not in instructions[0]
    assert "THE LAST RUN ON THIS TICKET FAILED" in instructions[1] and "test_1" in instructions[1]
    assert "return an int" in instructions[3]
    t = store.load(project)["tickets"][0]
    assert t["status"] == "failed" and "escalation ladder" in t["history"][-1]["note"]


def test_a_spec_leaf_that_hits_a_contradiction_goes_to_the_user_at_once(project, monkeypatch):
    runs = []
    way_out = builder_agent.CONTRADICTION.format(reqs="REQ-2", how=builder_agent.ASK)

    def builder(pid, stop_ev, role, instruction, focus=None, squash=None, ref=None):
        runs.append(role)
        return {"ok": False, "result": "no", "refused": f"error: finish refused\nREQ-2 check: FAIL{way_out}"}

    monkeypatch.setattr(build, "run_builder", builder)
    spec_leaf(project)
    features.work_tickets(project, threading.Event(), "F1", "Feature F1", "development")
    t = store.load(project)["tickets"][0]
    assert runs == ["leaf:TKT-1"] and t["status"] == "failed" and t["failures"][-1]["kind"] == "contradiction"
    assert "contradiction" in t["history"][-1]["note"]


def test_qa_failures_take_a_spec_leaf_up_the_ladder_too(project, monkeypatch):
    from app.agents import supervisor
    monkeypatch.setattr(supervisor.Supervisor, "verdict", lambda self: {
        "cause": "c", "category": "code", "plan": "1. p"})
    runs, _ = scripted_workers(monkeypatch, verdicts=[(False, ["REQ-1 check: FAIL"])] * 4)
    monkeypatch.setenv("TICKET_QA_MAX_FAILS", "1")
    spec_leaf(project)
    features.work_tickets(project, threading.Event(), "F1", "Feature F1", "development")
    assert [r[0] for r in runs] == ["leaf:TKT-1", "leaf:TKT-1", "builder:TKT-1", "builder:TKT-1"]
    assert store.load(project)["tickets"][0]["status"] == "failed"


def test_a_run_without_progress_is_the_tickets_failure_with_what_it_found(project, monkeypatch):
    def builder(pid, stop_ev, role, instruction, focus=None, squash=None, ref=None):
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


# --------------------------------------------------------------------------- one model at a time (core/swap.py)
def test_with_one_model_at_a_time_every_feature_is_planned_and_checked_before_any_is_built(project, monkeypatch):
    p = store.load(project)
    p["plan"]["features"][-1]["requirements"] = ["REQ-1"]
    p["plan"]["features"].append({"id": "F2", "goal": "b", "requirements": ["REQ-2"], "after": ["F1"]})
    feature_plan.normalize(p["plan"], REQS[:2])
    store.save(p)
    order = []
    monkeypatch.setattr(features, "_plan", lambda pid, ev, f, label: order.append(f["id"]))
    monkeypatch.setattr(acceptance, "ensure_checks", lambda pid, ev, only=None: order.append(("checks", only)))
    features.plan_ahead(project, threading.Event())
    assert order == []  # one model at a time is off: each feature is planned when it starts
    config.update({"LLM_SWAP": True})
    features.plan_ahead(project, threading.Event())
    assert order == ["F0", "F1", "F2", ("checks", {"REQ-1", "REQ-2"})]  # in plan order, the architecture first
    order.clear()
    store.mutate(project, lambda p: p["plan"].update(stack="Python 3"))  # built from stubs: no planner, only checks
    features.plan_ahead(project, threading.Event())
    assert order == [("checks", {"REQ-1", "REQ-2"})]


def test_the_ticket_for_the_loaded_model_is_taken_first(project, monkeypatch):
    from app.core import swap
    config.update({"MODEL_LEAF": "small", "LLM_MODEL": "big"})
    p = store.load(project)
    a = tickets.add(p, "F1", "escalated", requirements=["REQ-1"], files=["a.py"])
    b = tickets.add(p, "F1", "fresh", requirements=["REQ-2"], files=["b.py"])
    for _ in range(2):  # a failed twice on the leaf model: its next run is the builder's
        tickets.retry(p, a["id"], "w", "boom", max_retries=9, max_failures=0)
    store.save(p)
    monkeypatch.setattr(swap, "loaded", lambda: "small")
    took = tickets.take(store.load(project), "F1", "w", first=features.on_loaded(project))
    assert took["id"] == b["id"]
    monkeypatch.setattr(swap, "loaded", lambda: "big")
    assert tickets.take(store.load(project), "F1", "w", first=features.on_loaded(project))["id"] == a["id"]


def test_with_the_leaf_model_skipped_a_fresh_leaf_is_not_passed_over_for_one_that_keeps_failing(project, monkeypatch):
    """The recipe manager's F6 with the leaf model skipped: TKT-64, given back by the user with priority A, and four
    leaves that had never run waited behind six that had failed twice. Their step was still called the leaf model's,
    that model was not loaded, and what runs on the loaded model goes first."""
    from app.core import swap
    config.update({"MODEL_LEAF": "small", "LLM_MODEL": "big"})
    p = store.load(project)
    a = tickets.add(p, "F1", "keeps failing", requirements=["REQ-1"], files=["a.py"])
    b = tickets.add(p, "F1", "fresh", requirements=["REQ-2"], files=["b.py"])
    for _ in range(2):
        tickets.retry(p, a["id"], "w", "boom", max_retries=9, max_failures=0)
    store.save(p)
    monkeypatch.setattr(swap, "loaded", lambda: "big")
    monkeypatch.setattr(features.leafmodel, "off", lambda pid: True)  # both run on the builder model now
    assert tickets.take(store.load(project), "F1", "w", first=features.on_loaded(project))["id"] == b["id"]


def test_the_scrum_master_plans_the_features_that_may_start_and_at_most_two_after_them():
    plan = {"features": [{"id": f"F{i}", "status": "todo", "after": [f"F{i - 1}"] if i else []} for i in range(5)]}
    config.update({"PLAN_AHEAD": 2})
    assert [f["id"] for f in features.ahead(plan, set())] == ["F0", "F1", "F2"]
    plan["features"][0]["status"] = "done"
    plan["features"][1]["status"] = "active"
    assert [f["id"] for f in features.ahead(plan, {"F1"})] == ["F1", "F2", "F3"]
    config.update({"PLAN_AHEAD": 0})
    assert [f["id"] for f in features.ahead(plan, {"F1"})] == ["F1"]


def test_a_feature_does_not_verify_a_requirement_another_unfinished_feature_still_builds():
    """F1 owned REQ-1 with a CRUD and a search ticket; F6's tickets import recipes for REQ-1. F1 verifies REQ-1 only
    once it passed before (no regression), and F6 verifies it once F1 is finished."""
    p = {"requirements": [{"id": "REQ-1"}, {"id": "REQ-2"}],
         "plan": {"features": [{"id": "F1", "requirements": ["REQ-1"], "status": "active"},
                               {"id": "F2", "requirements": ["REQ-2"], "status": "todo"}]},
         "tickets": [{"id": "TKT-1", "feature": "F2", "status": "backlog", "requirements": ["REQ-2", "REQ-1"]}]}
    f1, f2 = p["plan"]["features"]
    assert features.accepted_scope(p, f1) == set() and features.accepted_scope(p, f2) == {"REQ-2"}
    p["requirements"][0]["result"] = {"passed": True}
    assert features.accepted_scope(p, f1) == {"REQ-1"}  # it passed before: it must not regress
    p["requirements"][0]["result"] = None
    p["tickets"][0]["status"] = "cancelled"
    assert features.accepted_scope(p, f1) == {"REQ-1"}
    p["tickets"][0]["status"] = "backlog"
    f1["status"] = "done"
    assert features.accepted_scope(p, f2) == {"REQ-1", "REQ-2"}  # the last feature that serves it verifies it


def test_a_remark_of_the_user_reaches_the_next_worker_before_the_old_checkpoint(project, monkeypatch):
    """The recipe manager's search ticket: the checkpoints said "implement the imports", so every next run did."""
    instructions = []

    def builder(pid, stop_ev, role, instruction, focus=None, squash=None, ref=None):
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


def test_tickets_that_name_a_directory_the_code_is_not_in_are_pointed_to_it_before_a_worker_starts(project,
                                                                                                   monkeypatch):
    ws = store.main_workspace(project)
    (ws / "src" / "app").mkdir(parents=True)
    (ws / "src" / "app" / "main.py").write_text("app = None\n")
    p = store.load(project)
    tickets.add(p, "F1", "vendors, in app/api/vendors.py", "story", requirements=["REQ-1"],
                files=["app/api/vendors.py"])
    store.save(p)
    pipeline.to_development(project)
    feature = build.enter(project, F1_BRANCH)
    runs, _ = scripted_workers(monkeypatch, [(True, [])])
    assert features.work_tickets(project, threading.Event(), "F1", "Feature F1", feature) == 1
    t = store.load(project)["tickets"][0]
    assert t["files"] == ["src/app/api/vendors.py"] and t["title"] == "vendors, in src/app/api/vendors.py"
    assert "WHERE THE CODE IS: in this repository the plan's `app/` is `src/app/`" in runs[0][2]
    assert any("the plan's app/ is src/app/ in the repository" in e["text"] for e in store.read_events(project, 0)[0])


def stuck(project):
    """F1 whose ticket for REQ-2 waits for one that FAILED for good: QA sends nothing back while the requirement is
    still being built, and no worker can take either."""
    p = store.load(project)
    a = tickets.add(p, "F1", "import")
    b = tickets.add(p, "F1", "uses import", "story", requirements=["REQ-2"], depends_on=[a["id"]])
    tickets.give_up(p, a["id"], "scrum-master", "failed 8 times in all")
    store.save(p)
    pipeline.to_development(project)
    features._save_feature(project, "F1", status="active")
    return a["id"], b["id"]


def test_a_qa_round_that_would_judge_the_same_as_the_failed_one_before_is_not_run(project, monkeypatch):
    """The recipe manager's F4: its tickets waited for a dependency that never came, QA failed, nothing could be
    sent back, and the next round judged the same code: four rounds in four minutes, then the feature was out of
    rounds."""
    monkeypatch.setenv("FEATURE_MAX_ITERATIONS", "6")
    calls = scripted_verify(monkeypatch, [["REQ-2"]] * 6)
    runs, _ = scripted_workers(monkeypatch)
    a, b = stuck(project)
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
    assert "Feature F1 fails QA (REQ-2) and no ticket of it can be worked on" in p["phase_detail"]
    assert f"{b} waits for {a}" in p["phase_detail"] and f"{a} failed" in p["phase_detail"]
    assert "Another round would judge the same code with the same checks" in p["phase_detail"]
    assert [t for k, t in said if k == "warn" and "QA round 2/6 not run" in t]
    assert features._rounds(project, threading.Event(), "F1", "Feature F1") is False  # "continue": QA looks once
    assert len(calls) == 2 and store.load(project)["plan"]["features"][1]["rounds"] == 2


def test_with_carry_over_a_feature_nothing_can_change_is_carried_at_once(project, monkeypatch):
    monkeypatch.setenv("FEATURE_ON_FAIL", "carry_over")
    monkeypatch.setenv("FEATURE_MAX_ITERATIONS", "6")
    calls = scripted_verify(monkeypatch, [["REQ-2"]] * 6)
    scripted_workers(monkeypatch)
    stuck(project)
    assert features._rounds(project, threading.Event(), "F1", "Feature F1") is True
    s = store.load(project)["plan"]["features"][1]
    assert (s["status"], s["carried"], s["rounds"]) == ("carried", ["REQ-2"], 1) and len(calls) == 1


def test_a_round_is_run_again_when_a_check_or_the_code_changed_or_another_lane_still_builds(project, monkeypatch):
    monkeypatch.setenv("FEATURE_MAX_ITERATIONS", "3")
    scripted_workers(monkeypatch)
    a, b = stuck(project)
    calls = []

    def verify_and(change):
        def fake(pid, stop_ev, scope=None, smoke_blocks=True, label="", later=None, review=True):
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

    calls.clear()
    p = store.load(project)
    other = tickets.add(p, "F2", "the importer of another feature")
    tickets.set_depends(p, b, [a, other["id"]])
    store.save(p)
    monkeypatch.setattr(verify, "verify", verify_and(lambda n: None))
    monkeypatch.setattr(features.runner, "lanes_running", lambda pid: {"F1", "F2"})
    features._rounds(project, threading.Event(), "F1", "Feature F1")
    assert len(calls) == 3  # F2 is building what F1's ticket waits for: its QA goes on as before
    monkeypatch.setattr(features.runner, "lanes_running", lambda pid: {"F1"})
    calls.clear()
    features._rounds(project, threading.Event(), "F1", "Feature F1")
    assert len(calls) == 1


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

    def fake_verify(pid, stop_ev, scope=None, smoke_blocks=True, label="", later=None, review=True):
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
