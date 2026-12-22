import threading

import pytest

from app.agents.qa import TicketQA
from app.core import store
from app.loop import acceptance, ticket_qa, verify
from app.project import feature_plan, tickets

REQS = ["REQ-1", "REQ-2", "REQ-3"]


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("calc", "test")
    p["requirements"] = [{"id": r, "title": r, "description": "", "acceptance_criteria": [],
                          "verification": "automated", "priority": "must", "check": {"command": f"bash {r}.sh"}}
                         for r in REQS]
    p["plan"] = {"stack": "py", "contract": "c", "tasks": [],
                 "features": [{"id": "F1", "goal": "a", "requirements": ["REQ-1"]},
                             {"id": "F2", "goal": "b", "requirements": ["REQ-2", "REQ-3"]}]}
    feature_plan.normalize(p["plan"], REQS)
    p["requirements"][0]["result"] = {"passed": True}  # F1 is done
    p["plan"]["features"][1]["status"] = "done"  # finished features are F2's regression scope
    a = tickets.add(p, "F2", "api", requirements=["REQ-2"])
    tickets.add(p, "F2", "ui", requirements=["REQ-2"])
    tickets.add(p, "F2", "errors", requirements=["REQ-3"])
    tickets.set_status(p, a["id"], "done", "qa")
    store.save(p)
    return p["id"]


def test_scope_is_what_the_ticket_completes_plus_what_passed_before(project):
    p = store.load(project)
    ui, errors = tickets.get(p, "TKT-2"), tickets.get(p, "TKT-3")
    assert ticket_qa.completes(p, ui) == {"REQ-2"}  # the other REQ-2 ticket is done
    assert ticket_qa.scope_for(p, ui) == {"REQ-1", "REQ-2"}
    tickets.set_status(p, "TKT-1", "backlog", "qa")
    assert ticket_qa.scope_for(p, ui) == {"REQ-1"}  # REQ-2 is not complete yet: only regressions
    assert ticket_qa.scope_for(p, errors) == {"REQ-1", "REQ-3"}


def test_a_feature_that_ended_meanwhile_is_held_only_once_its_work_is_on_this_branch(project):
    """The recipe manager's F4 ended while F6's lane ran: REQ-4 passed, and TKT-64 of F6 was FAILED for the user on
    "REQ-4 check: FAIL", twenty minutes later, with no vendor code on its branch."""
    from app.workspace import branches, clones

    from ..gitrepo import git

    def feature(p, sid):
        return next(s for s in p["plan"]["features"] if s["id"] == sid)
    one, two = "loopsmith-ai/feature-1/a", "loopsmith-ai/feature-2/b"
    branches.ensure_dev(store.main_workspace(project))
    clones.ensure(project, "F2", two)  # F2's lane starts
    first = clones.ensure(project, "F1", one)
    (first / "vendors.py").write_text("x = 1\n")
    git(first, "add", "-A")
    git(first, "commit", "-q", "-m", "TKT-9")
    assert clones.collect(project, "F1", one)  # F1 ends meanwhile: it is in development, not in F2's clone
    store.mutate(project, lambda p: feature(p, "F1").update(branch=one))
    p = store.load(project)
    ui = tickets.get(p, "TKT-2")
    assert ticket_qa.scope_for(p, ui) == {"REQ-1", "REQ-2"}  # in main: all of it is there
    with store.in_feature(project, "F2"):
        assert not (store.workspace(project) / "vendors.py").exists()
        assert ticket_qa.not_here(p, feature(p, "F2")) == {"REQ-1"}
        assert ticket_qa.scope_for(p, ui) == {"REQ-2"}  # REQ-1's check cannot pass here yet: not held
        store.git_commit(project, "save")
        assert clones.refresh(project, "F2")  # before the feature's QA round development comes in
        assert ticket_qa.scope_for(store.load(project), ui) == {"REQ-1", "REQ-2"}  # and it must not regress


def test_the_bug_filed_for_a_requirements_check_answers_for_it_whoever_else_is_open(project):
    """The recipe manager's "REQ-2 fails QA" passed QA with REQ-2's check at 1 of 11: the story had been continued,
    the failed tickets of REQ-2 were open again, and the bug was held to nothing of REQ-2."""
    p = store.load(project)
    bug = tickets.file_bug(p, "F2", "REQ-2", "REQ-2 fails QA", "10 of 11 criteria fail", ["REQ-2"], "round 1")
    assert [t["status"] for t in tickets.owners(p, "F2", "REQ-2") if t["id"] != bug["id"]] == ["done", "ready"]
    assert ticket_qa.completes(p, bug) == {"REQ-2"} and "REQ-2" in ticket_qa.scope_for(p, bug)
    assert ticket_qa.completes(p, tickets.get(p, "TKT-2")) == set()  # an ordinary ticket beside it: as before
    gate = tickets.file_bug(p, "F2", "gate:tests", "the tests gate fails QA", "1 failed", [], "round 1")
    assert ticket_qa.completes(p, gate) == set()  # a bug of a gate serves no requirement


def test_a_requirement_another_unfinished_feature_serves_too_is_not_completed_here(project):
    """The recipe manager's F1 search ticket was held to REQ-1's web, PDF and Word imports, which F6's tickets build."""
    p = store.load(project)
    p["plan"]["features"].append({**p["plan"]["features"][-1], "id": "F3", "goal": "imports", "requirements": []})
    imports = tickets.add(p, "F3", "imports", requirements=["REQ-3"])
    errors = tickets.get(p, "TKT-3")
    assert ticket_qa.completes(p, errors) == set() and ticket_qa.scope_for(p, errors) == {"REQ-1"}
    imports["status"] = "cancelled"  # a cancelled ticket builds nothing
    assert ticket_qa.completes(p, errors) == {"REQ-3"}
    imports["status"] = "backlog"
    p["plan"]["features"][-1]["status"] = "done"  # merged already: nothing of REQ-3 is still to come
    assert ticket_qa.completes(p, errors) == {"REQ-3"}


def fake_verify(monkeypatch, failing=(), gates=None, verdict=None):
    seen = {}

    def run(pid, stop_ev, scope=None, smoke_blocks=True, label="", later=None, review=True):
        seen.update(scope=scope, label=label, smoke_blocks=smoke_blocks)
        return [{"id": r, "passed": r not in failing, "outcome": "FAIL" if r in failing else "PASS",
                 "check": {"command": f"bash {r}.sh", "exit": 1, "output": "boom"} if r in failing else None,
                 "verdict": verdict if r in failing else None} for r in sorted(scope)], gates or {}

    monkeypatch.setattr(verify, "verify", run)
    return seen


def test_a_failing_requirement_is_a_finding_and_the_agent_is_not_asked(project, monkeypatch):
    seen = fake_verify(monkeypatch, failing=["REQ-2"])
    monkeypatch.setattr(TicketQA, "verdict", lambda self: pytest.fail("not needed"))
    passed, findings = ticket_qa.check(project, threading.Event(), "TKT-2", ["ui.py"])
    assert not passed and len(findings) == 1 and "Requirement REQ-2 FAILS verification" in findings[0]
    assert seen == {"scope": {"REQ-1", "REQ-2"}, "label": "TKT-2 QA", "smoke_blocks": False}


def test_a_failing_test_gate_is_a_finding(project, monkeypatch):
    fake_verify(monkeypatch, gates={"tests": {"passed": False, "skipped": False, "command": "pytest", "exit": 1,
                                              "output": "1 failed"}})
    passed, findings = ticket_qa.check(project, threading.Event(), "TKT-3", [])
    assert not passed and findings[0].startswith("The project's own unit tests FAIL verification")


def test_a_groundwork_ticket_does_not_complete_a_later_features_requirements(project):
    p = store.load(project)
    p["plan"]["features"].insert(0, {"id": "F0", "goal": "skeleton", "requirements": [], "status": "todo"})
    for f in p["plan"]["features"]:
        f["status"] = "todo"  # while F0 builds, no other feature has finished
    t = tickets.add(p, "F0", "models", requirements=["REQ-2", "REQ-3"])
    assert ticket_qa.completes(p, t) == set()
    assert ticket_qa.scope_for(p, t) == set()  # nothing passed before F0 either


RUN_FAILS = {"run": {"passed": False, "skipped": False, "stage": "ready", "detail": "not ready", "output": "",
                     "log": "GET /health 404"}}


def started_with(project, tid, gates):
    p = store.load(project)
    p["gates"] = gates
    tickets.get(p, tid)["gate_baseline"] = ticket_qa.gate_baseline(p)
    store.save(p)


def test_owed_gates():
    assert ticket_qa.owed_gates({}) == {"tests"}  # nothing ran yet: own tests yes, whether the app runs no
    assert ticket_qa.owed_gates({"gate_baseline": {"tests": True, "run": True}}) == {"tests", "run"}
    assert ticket_qa.owed_gates({"gate_baseline": {"tests": False, "run": False}}) == set()
    assert ticket_qa.owed_gates({"key": "gate:run", "gate_baseline": {"tests": False, "run": False}}) == {"run"}


def test_a_run_gate_that_failed_before_the_ticket_does_not_fail_it(project, monkeypatch):
    started_with(project, "TKT-3", RUN_FAILS)
    fake_verify(monkeypatch, gates=RUN_FAILS)
    infos = []
    monkeypatch.setattr(TicketQA, "verdict", lambda self: infos.append(self.round_info) or
                        {"passed": True})
    assert ticket_qa.check(project, threading.Event(), "TKT-3", []) == (True, [])
    assert "Failing gate(s) run: not this ticket's to fix" in infos[0]


def test_a_ticket_that_breaks_a_passing_run_gate_fails(project, monkeypatch):
    started_with(project, "TKT-3", {"run": {**RUN_FAILS["run"], "passed": True}})
    fake_verify(monkeypatch, gates=RUN_FAILS)
    monkeypatch.setattr(TicketQA, "verdict", lambda self: pytest.fail("not needed"))
    passed, findings = ticket_qa.check(project, threading.Event(), "TKT-3", [])
    assert not passed and findings[0].startswith("The app FAILS verification in the run phase")


def test_the_run_gate_bug_is_held_to_the_run_gate(project, monkeypatch):
    p = store.load(project)
    bug = tickets.file_bug(p, "F2", "gate:run", "the run gate fails QA", "run fails", [], "F2 QA round 1")
    store.save(p)
    started_with(project, bug["id"], RUN_FAILS)
    fake_verify(monkeypatch, gates=RUN_FAILS)
    passed, findings = ticket_qa.check(project, threading.Event(), bug["id"], [])
    assert not passed and findings[0].startswith("The app FAILS verification in the run phase")


def test_when_everything_passes_the_qa_agent_decides(project, monkeypatch):
    fake_verify(monkeypatch)
    verdicts = [{"passed": False, "evidence": "no error message", "fix_instructions": "print to stderr",
                 "repro_steps": ["calc add x 1"]}, {"passed": True, "evidence": "ok"}]
    monkeypatch.setattr(TicketQA, "verdict", lambda self: verdicts.pop(0))
    passed, findings = ticket_qa.check(project, threading.Event(), "TKT-3", ["calc.py"])
    assert not passed and findings == ["no error message\nFix: print to stderr\n- calc add x 1"]
    assert ticket_qa.check(project, threading.Event(), "TKT-3", ["calc.py"]) == (True, [])


def test_the_qa_agent_sends_a_ticket_back_only_so_often(project, monkeypatch):
    """The recipe manager's TKT-115: its checks passed four times and the QA agent sent it back four times, for the
    route's parameters, then the tables, then the ids, then the route again; six leaves waited behind it."""
    fake_verify(monkeypatch)
    asked = []
    monkeypatch.setattr(TicketQA, "verdict", lambda self: asked.append(1) or
                        {"passed": False, "evidence": f"finding {len(asked)}", "fix_instructions": ""})
    for n in (1, 2):
        assert ticket_qa.check(project, threading.Event(), "TKT-3", ["calc.py"]) == (False, [f"finding {n}"])
        assert tickets.get(store.load(project), "TKT-3")["judge_fails"] == n
    assert ticket_qa.check(project, threading.Event(), "TKT-3", ["calc.py"]) == (True, [])  # its checks decide
    assert len(asked) == 2  # the agent is not run a third time
    said = tickets.get(store.load(project), "TKT-3")["comments"][-1]
    assert said["by"] == "qa" and "sent it back 2 times" in said["text"] and "feature's QA round" in said["text"]
    fake_verify(monkeypatch, failing=["REQ-3"])  # a failing check still fails it: only the agent is bounded
    assert ticket_qa.check(project, threading.Event(), "TKT-3", ["calc.py"])[0] is False


def test_the_qa_agents_rounds_start_again_with_a_new_budget_and_have_no_limit_at_zero(project, monkeypatch):
    fake_verify(monkeypatch)
    monkeypatch.setattr(TicketQA, "verdict", lambda self: {"passed": False, "evidence": "no", "fix_instructions": ""})
    for _ in range(2):
        ticket_qa.check(project, threading.Event(), "TKT-3", [])
    assert ticket_qa.judged_out(tickets.get(store.load(project), "TKT-3"))
    monkeypatch.setattr(ticket_qa.config, "TICKET_JUDGE_ROUNDS", 0, raising=False)
    assert not ticket_qa.judged_out(tickets.get(store.load(project), "TKT-3"))  # 0: no limit
    monkeypatch.setattr(ticket_qa.config, "TICKET_JUDGE_ROUNDS", 2, raising=False)

    def given_back(p):
        tickets.give_up(p, "TKT-3", "qa", "failed QA 4 times in a row")
        return tickets.hand_over(p, "TKT-3", "builder")
    t = store.mutate(project, given_back)
    assert t["judge_fails"] == 0 and not ticket_qa.judged_out(t)  # the user gave it back: the agent reads it again


def test_an_invalid_check_goes_to_the_verifier_not_to_the_worker(project, monkeypatch):
    fake_verify(monkeypatch, failing=["REQ-3"], verdict={"check_is_wrong": True, "evidence": "set -e"})
    disputes = []
    monkeypatch.setattr(acceptance, "resolve_disputes", lambda pid, ev, d: disputes.extend(d))
    monkeypatch.setattr(TicketQA, "verdict", lambda self: {"passed": True})
    assert ticket_qa.check(project, threading.Event(), "TKT-3", []) == (True, [])
    assert disputes == [{"req_id": "REQ-3", "reason": "Reviewer: set -e"}]


def test_a_missing_verdict_is_no_finding_for_the_worker(project, monkeypatch):
    fake_verify(monkeypatch)
    monkeypatch.setattr(TicketQA, "verdict", lambda self: {"passed": False, "no_verdict": True, "missing": "is it?"})
    with pytest.raises(ticket_qa.NoVerdict, match="is it"):
        ticket_qa.check(project, threading.Event(), "TKT-2", [])


def by_criteria(failing, passing):
    """A check's result as verify.run_check gives it, judged by its criteria."""
    return {"command": "pytest", "exit": 1, "passed": False, "output": "FAILED test_REQ_2_1 - assert 500 == 200",
            "criteria": {"passed": False, "by": "criteria", "later": [],
                         "criteria": {**{c: False for c in failing}, **{c: True for c in passing}}}}


def specified(pid, tid, criteria):
    store.mutate(pid, lambda p: tickets.get(p, tid).update(files=["ui.py"], criteria=criteria) or p)


def test_the_last_leaf_of_a_requirement_answers_for_its_own_criteria_only(project, monkeypatch):
    """The recipe manager's TKT-42 owned REQ-4.8, .10 and .11, which passed; its finish was refused, twice an hour,
    for eight criteria of tickets that were done long before. So was the last leaf of the other two features."""
    specified(project, "TKT-2", ["REQ-2.3"])
    check = by_criteria(["REQ-2.1", "REQ-2.2"], ["REQ-2.3"])
    monkeypatch.setattr(verify, "verify", lambda pid, stop_ev, scope=None, **k: (
        [{"id": r, "passed": r != "REQ-2", "outcome": "PASS" if r != "REQ-2" else "FAIL",
          "check": check if r == "REQ-2" else None, "verdict": None} for r in sorted(scope)], {}))
    monkeypatch.setattr(TicketQA, "verdict", lambda self: pytest.fail("a leaf is not reviewed"))
    assert ticket_qa.check(project, threading.Event(), "TKT-2", ["ui.py"]) == (True, [])
    p = store.load(project)
    (bug,) = [t for t in tickets.for_feature(p, "F2") if t["type"] == "bug"]
    assert bug["key"] == "criteria:REQ-2" and bug["requirements"] == ["REQ-2"] and bug["priority"] == "A"
    assert bug["title"] == "REQ-2: REQ-2.1, REQ-2.2 are not met" and not bug.get("files")
    assert "TKT-2" in bug["description"] and "assert 500 == 200" in bug["description"]
    assert "its own: REQ-2.3" in bug["description"]
    assert ticket_qa.completes(p, tickets.get(p, "TKT-2")) == set()  # the bug serves REQ-2 and is open
    tickets.set_status(p, "TKT-2", "done", "qa")
    assert ticket_qa.completes(p, bug) == {"REQ-2"}  # and is held to all of its check: it has no files to stay in
    ticket_qa.check(project, threading.Event(), "TKT-2", ["ui.py"])  # the same finding again: the same bug
    assert len([t for t in tickets.for_feature(store.load(project), "F2") if t["type"] == "bug"]) == 1


def test_the_last_leaf_answers_for_its_own_failing_criteria_and_hands_the_others_on(project, monkeypatch):
    """TKT-23 owned REQ-2.2 and .6 of eleven failing criteria and was held to all eleven: six runs, three of them to
    the step limit."""
    specified(project, "TKT-2", ["REQ-2.2"])
    check = by_criteria(["REQ-2.1", "REQ-2.2"], [])
    check["output"] = "FAILED t.py::test_REQ_2_1_a - assert 500 == 200\nFAILED t.py::test_REQ_2_2_b - got 422\n1 passed"
    monkeypatch.setattr(verify, "verify", lambda pid, stop_ev, scope=None, **k: (
        [{"id": r, "passed": r != "REQ-2", "outcome": "PASS" if r != "REQ-2" else "FAIL",
          "check": check if r == "REQ-2" else None, "verdict": None} for r in sorted(scope)], {}))
    passed, (finding,) = ticket_qa.check(project, threading.Event(), "TKT-2", ["ui.py"])
    assert not passed and finding.startswith("REQ-2: this ticket's criteria REQ-2.2 FAIL the acceptance check")
    assert "got 422" in finding and "assert 500" not in finding  # what the check says about its own, not the others
    (bug,) = [t for t in tickets.for_feature(store.load(project), "F2") if t["type"] == "bug"]
    assert bug["title"] == "REQ-2: REQ-2.1 are not met" and "its own: REQ-2.2" in bug["description"]


def test_a_leaf_is_held_to_the_whole_check_when_it_does_not_say_which_criteria_fail(project, monkeypatch):
    specified(project, "TKT-2", ["REQ-2.3"])
    check = {"command": "pytest", "exit": 2, "passed": False, "output": "ImportError",
             "criteria": {"passed": False, "by": "exit", "criteria": {}, "later": []}}
    monkeypatch.setattr(verify, "verify", lambda pid, stop_ev, scope=None, **k: (
        [{"id": r, "passed": r != "REQ-2", "outcome": "PASS" if r != "REQ-2" else "FAIL",
          "check": check if r == "REQ-2" else None, "verdict": None} for r in sorted(scope)], {}))
    passed, findings = ticket_qa.check(project, threading.Event(), "TKT-2", ["ui.py"])
    assert not passed and "Requirement REQ-2 FAILS verification" in findings[0]
    assert not [t for t in tickets.for_feature(store.load(project), "F2") if t["type"] == "bug"]


def test_what_a_leaf_answers_for(project):
    p = store.load(project)
    assert ticket_qa.split(tickets.get(p, "TKT-2"), by_criteria(["REQ-2.1"], [])) is None  # no specified leaf
    leaf = {"id": "TKT-9", "feature": "F2", "files": ["a.py"], "criteria": ["REQ-2.10", "REQ-2.2", "REQ-3.1"]}
    assert ticket_qa.split(leaf, by_criteria(["REQ-2.11", "REQ-2.2"], ["REQ-2.10"])) == (["REQ-2.2"], ["REQ-2.11"])
    assert ticket_qa.split(leaf, None) is None
    untested = by_criteria(["REQ-2.1"], [])
    untested["criteria"]["criteria"]["REQ-2.2"] = None  # the check has no test for it: not the leaf's to make pass
    assert ticket_qa.split(leaf, untested) == ([], ["REQ-2.1", "REQ-2.2"])
    p["requirements"][2]["acceptance_criteria"] = ["a"]
    assert ticket_qa.own_criteria(p, leaf) == {"REQ-2": ["REQ-2.10", "REQ-2.2"], "REQ-3": ["REQ-3.1"]}
    assert ticket_qa.own_criteria(p, tickets.get(p, "TKT-2")) == {}
    tickets.set_status(p, "TKT-1", "backlog", "qa")
    assert ticket_qa.still_open(p, tickets.get(p, "TKT-2"), "REQ-2") == "TKT-1 is"


def test_in_a_designed_project_only_a_ticket_that_changed_more_than_code_keeps_the_qa_judge():
    p = {"stub_plan": {"stubs": {"m.py:a": {}}}}
    assert ticket_qa.judged({}, ["m.py"]) and ticket_qa.judged({"stub_plan": {"stubs": {}}}, ["m.py"])
    assert not ticket_qa.judged(p, ["m.py", "tests/test_m.py"]) and ticket_qa.judged(p, ["m.py", "static/App.TSX"])
    assert ticket_qa.judged(p, ["README.md"]) and ticket_qa.judged(p, [])


def test_a_code_ticket_of_a_designed_project_passes_on_its_checks_alone(project, monkeypatch):
    fake_verify(monkeypatch)
    monkeypatch.setattr(TicketQA, "verdict", lambda self: pytest.fail("no judge for a code ticket"))
    store.mutate(project, lambda p: p.update(stub_plan={"stubs": {"calc.py:add": {}}}))
    assert ticket_qa.check(project, threading.Event(), "TKT-3", ["calc.py"]) == (True, [])
    monkeypatch.setattr(TicketQA, "verdict", lambda self: {"passed": True})
    assert ticket_qa.check(project, threading.Event(), "TKT-3", ["calc.py", "static/app.js"]) == (True, [])
