import threading

import pytest

from app.agents import supervisor
from app.core import store, workers
from app.loop import environment, lanehalt, plan_repair
from app.project import clarify, tickets

MISSING = "ModuleNotFoundError: No module named 'sqlalchemy'"


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    events = []
    monkeypatch.setattr(store, "emit", lambda pid, kind, text, **k: events.append((kind, text)))
    monkeypatch.setenv("LANE_HALT_AFTER", "2")
    monkeypatch.setattr(environment, "configure", lambda *a, **k: {"status": "failed", "summary": "no DevOps here"})
    p = store.create_project("recipes", "a recipe manager")
    p["plan"] = {"contract": "", "features": [{"id": "F0"}]}
    ids = [tickets.add(p, "F0", f"repository {i}")["id"] for i in range(3)]
    store.save(p)
    return p["id"], ids, events


CLOCK = iter(range(1000, 100000))  # failures one second apart: their order is never in doubt


def fail(pid, tids, text=MISSING):
    def change(p):
        for tid in tids:
            tickets.record_failure(tickets.get(p, tid), "run", text)["t"] = float(next(CLOCK))
        return p
    store.mutate(pid, change)


def diagnosis(monkeypatch, d):
    seen = []

    def verdict(self):
        assert workers._only_default.get()  # on the default server, never the slow extra one
        seen.append((self.tid, self.common, self.others))
        return {"cause": "sqlalchemy is not installed", "plan": "1. install it", "evidence": "", "question": "", **d}
    monkeypatch.setattr(supervisor.Supervisor, "verdict", verdict)
    return seen


def test_one_failing_ticket_halts_nothing(project):
    pid, ids, _ = project
    fail(pid, ids[:1])
    assert lanehalt.found(pid, "F0") == ([], [])


def test_the_supervisor_diagnoses_a_shared_failure_once_for_all_its_tickets(project, monkeypatch):
    pid, ids, events = project
    seen = diagnosis(monkeypatch, {"category": "code"})
    fail(pid, ids[:2])
    keys, tids = lanehalt.found(pid, "F0")
    assert (keys, tids) == (["missing:sqlalchemy"], ids[:2])
    lanehalt.settle(pid, threading.Event(), "F0", "Feature F0", keys, tids)
    assert seen == [(ids[0], ["missing:sqlalchemy"], [ids[1]])]
    p = store.load(pid)
    for tid in tids:
        assert "Lane halted" in tickets.latest_diagnosis(tickets.get(p, tid))
    assert any(kind == "warn" and "the lane halts" in text for kind, text in events)
    assert lanehalt.found(pid, "F0") == ([], [])  # dealt with: the old failures do not halt it again
    assert p["plan"]["features"][0]["halts"][0]["keys"] == ["missing:sqlalchemy"]


def test_an_environment_cause_goes_to_devops_told_what_is_broken(project, monkeypatch):
    pid, ids, _ = project
    diagnosis(monkeypatch, {"category": "environment"})
    asked = []
    monkeypatch.setattr(environment, "configure",
                        lambda pid, ev, meter, force, problem: asked.append((force, problem)) or {"status": "ready"})
    fail(pid, ids[:2])
    d = lanehalt.settle(pid, threading.Event(), "F0", "F0", *lanehalt.found(pid, "F0"))
    assert d["fixed_by"] == "devops" and asked[0][0] is True and "sqlalchemy is not installed" in asked[0][1]
    assert len(store.load(pid)["tickets"]) == 3  # no repair ticket


def test_what_devops_cannot_fix_becomes_a_repair_ticket_on_the_builder_model(project, monkeypatch):
    pid, ids, _ = project
    diagnosis(monkeypatch, {"category": "environment"})
    monkeypatch.setattr(environment, "configure", lambda *a, **k: {"status": "failed", "summary": "npm module"})
    fail(pid, ids[:2])
    d = lanehalt.settle(pid, threading.Event(), "F0", "F0", *lanehalt.found(pid, "F0"))
    p = store.load(pid)
    fix = tickets.get(p, d["fixed_by"])
    assert fix["priority"] == "A" and fix["type"] == "bug" and not fix["files"]  # no leaf ladder: the builder model
    assert "DevOps could not fix the environment: npm module" in fix["description"]
    for tid in ids[:2]:
        assert fix["id"] in tickets.get(p, tid)["depends_on"]  # they wait for the repair
    assert fix["id"] not in tickets.get(p, ids[2])["depends_on"]
    assert fix["status"] == "ready"
    assert fix["repairs"] == tickets.get(p, ids[0])["failures"][-1]["keys"] != []  # what its finish is held to


def test_a_plan_cause_is_repaired_and_falls_back_to_a_ticket(project, monkeypatch):
    pid, ids, _ = project
    diagnosis(monkeypatch, {"category": "plan"})
    monkeypatch.setattr(plan_repair, "repair", lambda pid, ev, why: "setup: pip install -e .")
    fail(pid, ids[:2], "run: FAIL")
    assert lanehalt.settle(pid, threading.Event(), "F0", "F0", *lanehalt.found(pid, "F0"))["fixed_by"] == "plan"
    monkeypatch.setattr(plan_repair, "repair", lambda pid, ev, why: "")
    (store.main_workspace(pid) / "tests").mkdir(parents=True, exist_ok=True)  # a test the branch has: a shared one
    (store.main_workspace(pid) / "tests" / "test_db.py").write_text("def test_x(): assert False\n")
    fail(pid, ids[1:], "FAILED tests/test_db.py::test_x")
    d = lanehalt.settle(pid, threading.Event(), "F0", "F0", *lanehalt.found(pid, "F0"))
    assert d["fixed_by"].startswith("TKT-")


def test_a_question_waits_on_the_repair_ticket_so_the_lane_waits_for_the_user(project, monkeypatch):
    pid, ids, _ = project
    diagnosis(monkeypatch, {"category": "needs_user", "question": "SQLite or Postgres?"})
    fail(pid, ids[:2])
    d = lanehalt.settle(pid, threading.Event(), "F0", "F0", *lanehalt.found(pid, "F0"))
    p = store.load(pid)
    fix = tickets.get(p, d["fixed_by"])
    assert fix["status"] == "blocked" and fix["waiting_on"]
    assert clarify.open_for(p, "ticket", fix["id"])["question"] == "SQLite or Postgres?"


def test_halting_again_on_the_same_reason_hands_the_tickets_to_the_user(project, monkeypatch):
    pid, ids, events = project
    seen = diagnosis(monkeypatch, {"category": "code"})
    fail(pid, ids[:2])
    lanehalt.settle(pid, threading.Event(), "F0", "F0", *lanehalt.found(pid, "F0"))
    fail(pid, ids[1:])
    d = lanehalt.settle(pid, threading.Event(), "F0", "F0", *lanehalt.found(pid, "F0"))
    assert d["fixed_by"] == "user" and len(seen) == 1  # no second diagnosis of the same
    p = store.load(pid)
    assert [tickets.get(p, t)["status"] for t in ids[1:]] == ["failed", "failed"]
    assert any("FAILED, they wait for you" in text for _, text in events)


def test_a_ticket_failed_on_the_shared_cause_is_built_again_once_it_is_repaired(project, monkeypatch):
    pid, ids, _ = project
    diagnosis(monkeypatch, {"category": "code"})
    fail(pid, ids[:2])
    store.mutate(pid, lambda p: tickets.give_up(p, ids[0], "builder", "out of retries"))
    d = lanehalt.settle(pid, threading.Event(), "F0", "F0", *lanehalt.found(pid, "F0"))
    t = tickets.get(store.load(pid), ids[0])
    assert t["status"] in ("backlog", "blocked") and d["fixed_by"] in t["depends_on"]  # waits for the repair


def test_a_missing_module_goes_to_devops_whatever_the_diagnosis_says(project, monkeypatch):
    """The recipe manager: the supervisor's sandbox had sqlalchemy installed by hand, so it blamed the tests."""
    pid, ids, _ = project
    diagnosis(monkeypatch, {"category": "plan"})
    asked = []
    monkeypatch.setattr(environment, "configure",
                        lambda pid, ev, meter, force, problem: asked.append(problem) or {"status": "ready"})
    monkeypatch.setattr(plan_repair, "repair", lambda *a: pytest.fail("DevOps fixed it: no plan repair"))
    fail(pid, ids[:2])
    d = lanehalt.settle(pid, threading.Event(), "F0", "F0", *lanehalt.found(pid, "F0"))
    assert d["fixed_by"] == "devops" and len(store.load(pid)["tickets"]) == 3  # no repair ticket
    assert "A fresh sandbox lacks what the tickets need (missing:sqlalchemy)" in asked[0]
    assert store.load(pid)["plan"]["features"][0]["halts"][0]["environment"] is True


def test_a_missing_module_halting_again_gets_its_environment_repair_before_the_user(project, monkeypatch):
    pid, ids, _ = project
    diagnosis(monkeypatch, {"category": "plan"})
    monkeypatch.setattr(plan_repair, "repair", lambda *a: "")
    fail(pid, ids[:2])
    lanehalt.settle(pid, threading.Event(), "F0", "F0", *lanehalt.found(pid, "F0"))

    def older(p):  # a halt from before missing modules went to DevOps
        p["plan"]["features"][0]["halts"][0].pop("environment")
        return p
    store.mutate(pid, older)
    asked = []
    monkeypatch.setattr(environment, "configure", lambda *a, **k: asked.append(1) or {"status": "ready"})
    fail(pid, ids[:2])
    assert lanehalt.settle(pid, threading.Event(), "F0", "F0", *lanehalt.found(pid, "F0"))["fixed_by"] == "devops"
    fail(pid, ids[:2])  # repaired, and still missing: now the user
    assert lanehalt.settle(pid, threading.Event(), "F0", "F0", *lanehalt.found(pid, "F0"))["fixed_by"] == "user"
    assert asked == [1]



def test_a_halt_cut_off_is_taken_up_again_when_the_lane_resumes(project, monkeypatch):
    """The recipe manager: Loopsmith was redeployed while the supervisor diagnosed TKT-11 and TKT-12. Their failures
    no longer counted for a halt, so TKT-11 would have stayed FAILED."""
    pid, ids, _ = project
    fail(pid, ids[:2])
    store.mutate(pid, lambda p: tickets.give_up(p, ids[0], "builder", "out of retries"))

    def cut(self):
        raise RuntimeError("the engine restarted")
    monkeypatch.setattr(supervisor.Supervisor, "verdict", cut)
    with pytest.raises(RuntimeError):
        lanehalt.settle(pid, threading.Event(), "F0", "F0", *lanehalt.found(pid, "F0"))
    assert lanehalt.found(pid, "F0") == (["missing:sqlalchemy"], ids[:2])  # still to settle
    seen = diagnosis(monkeypatch, {"category": "code"})
    d = lanehalt.settle(pid, threading.Event(), "F0", "F0", *lanehalt.found(pid, "F0"))
    assert seen and d["category"] == "code"  # not given up as "halting again on the same reason"
    p = store.load(pid)
    halts = p["plan"]["features"][0]["halts"]
    assert len(halts) == 1 and halts[0]["settled"] is True
    assert tickets.get(p, ids[0])["status"] != "failed"
    assert lanehalt.found(pid, "F0") == ([], [])


def test_a_halt_from_before_settling_was_recorded_is_not_taken_up_again(project):
    pid, ids, _ = project
    fail(pid, ids[:2])

    def older(p):
        p["plan"]["features"][0]["halted_at"] = 99999.0
        p["plan"]["features"][0]["halts"] = [{"at": 1.0, "upto": 99999.0, "keys": ["missing:x"], "tickets": ids[:2]}]
        return p
    store.mutate(pid, older)
    assert lanehalt.found(pid, "F0") == ([], [])


def test_a_test_file_each_leaf_wrote_in_its_own_clone_is_no_shared_failure(project):
    """The recipe manager's F2: TKT-25 and TKT-26 each wrote a tests/test_meal_plan_service.py in their own clone."""
    pid, ids, _ = project
    fail(pid, ids[:2], "FAILED tests/test_meal_plan_service.py::test_generate")
    assert lanehalt.found(pid, "F0") == ([], [])
    ws = store.main_workspace(pid)
    (ws / "tests").mkdir(parents=True, exist_ok=True)
    (ws / "tests" / "test_meal_plan_service.py").write_text("def test_generate(): assert False\n")
    assert lanehalt.found(pid, "F0") == (["tests/test_meal_plan_service.py::test_generate"], ids[:2])


def test_a_test_that_passes_on_the_features_branch_halts_nothing(project, monkeypatch):
    """The recipe manager's F6: TKT-55 and TKT-72 both changed the recipe service and each failed three tests of
    tests/test_recipe_service.py in its own clone, while all 116 tests of the branch passed. The lane halted, the
    supervisor found "no code changes are needed", and failing on them once more would have ended both tickets."""
    pid, ids, events = project
    ws = store.main_workspace(pid)
    (ws / "tests").mkdir(exist_ok=True)
    (ws / "tests" / "test_recipe_service.py").write_text("def test_import_logging(): assert True\n")
    fail(pid, ids[:2], "FAILED tests/test_recipe_service.py::test_import_logging")
    ran = []
    monkeypatch.setattr(lanehalt.deps, "install", lambda ws: None)
    lanehalt._on_branch.clear()
    monkeypatch.setattr(lanehalt.finish_gate, "done_when",
                        lambda ws, test, plan_test="": (ran.append(test), (True, ""))[1])
    assert lanehalt.found(pid, "F0") == ([], [])
    assert lanehalt.found(pid, "F0") == ([], []) and ran == ["tests/test_recipe_service.py::test_import_logging"]
    assert any("passes on the feature's branch" in text for _, text in events)
    lanehalt._on_branch.clear()  # the branch moved on (other code), and there the test fails
    monkeypatch.setattr(lanehalt.finish_gate, "done_when", lambda ws, test, plan_test="": (False, "1 failed"))
    assert lanehalt.found(pid, "F0") == (["tests/test_recipe_service.py::test_import_logging"], ids[:2])
    fail(pid, ids[2:3], "FAILED tests/test_other.py::test_only_one_ticket")  # what one ticket fails on is not run
    assert lanehalt.found(pid, "F0")[0] == ["tests/test_recipe_service.py::test_import_logging"]


def test_a_run_gate_that_passes_on_the_features_branch_halts_nothing(project, monkeypatch):
    """The recipe manager's F6: TKT-68 and TKT-74 each rewrote src/app/main.py in its own clone and the app started in
    neither. The lane halted on gate:run; failing on it once more, both were FAILED for the user. The branch's app
    started all along."""
    pid, ids, events = project
    fail(pid, ids[:2], "run: FAIL: the app did not get ready")
    store.mutate(pid, lambda p: p.setdefault("plan", {}).update(run={"start": "uvicorn app:app"}) or p)
    ran = []
    lanehalt._on_branch.clear()
    monkeypatch.setattr(lanehalt.finish_gate, "run_gate", lambda ws, p: (ran.append(ws), {"passed": True})[1])
    assert lanehalt.found(pid, "F0") == ([], [])
    assert lanehalt.found(pid, "F0") == ([], []) and len(ran) == 1  # once for the code the branch has
    assert any("the app runs on the feature's branch" in text for _, text in events)
    lanehalt._on_branch.clear()  # a new head, where the app does not start: the lane's
    monkeypatch.setattr(lanehalt.finish_gate, "run_gate", lambda ws, p: {"passed": False})
    assert lanehalt.found(pid, "F0") == (["gate:run"], ids[:2])
    lanehalt._on_branch.clear()  # no start command: nothing to run, the failure stays the lane's
    store.mutate(pid, lambda p: p["plan"].update(run={}) or p)
    monkeypatch.setattr(lanehalt.finish_gate, "run_gate", lambda ws, p: 1 / 0)
    assert lanehalt.found(pid, "F0") == (["gate:run"], ids[:2])
