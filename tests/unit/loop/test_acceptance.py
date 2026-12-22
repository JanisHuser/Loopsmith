import threading

import pytest

from app.agents.verifier import Verifier
from app.core import store
from app.loop import acceptance
from app.workspace import clones
from tests.unit import gitrepo


@pytest.fixture
def pid(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    monkeypatch.setattr(store, "emit", lambda *a, **k: None)
    p = store.create_project("calc", "test")
    p["requirements"] = [{"id": "REQ-1", "title": "r", "check": {"command": "bash old.sh"}, "fail_streak": 3},
                         {"id": "REQ-2", "title": "no check"}]
    store.save(p)
    return p["id"]


def settle(pid, rid="REQ-1"):
    return acceptance.settle_dispute(pid, threading.Event(), rid, "set -e aborts")


def test_an_upheld_check_stays_and_the_worker_reads_why(pid, monkeypatch):
    monkeypatch.setattr(Verifier, "review_dispute", lambda self, reason: (None, "criterion 2 asks for exit code 2"))
    out = settle(pid)
    assert out.startswith("UPHELD") and "exit code 2" in out
    assert store.load(pid)["requirements"][0]["check"] == {"command": "bash old.sh"}


def test_a_revised_check_counts_at_once(pid, monkeypatch):
    monkeypatch.setattr(Verifier, "review_dispute", lambda self, reason: ({"command": "bash new.sh"}, "dropped set -e"))
    assert settle(pid).startswith("REVISED: run the new check of REQ-1: `bash new.sh`")
    r = store.load(pid)["requirements"][0]
    assert r["check"] == {"command": "bash new.sh"} and r["fail_streak"] == 0


def test_only_a_locked_check_can_be_disputed(pid):
    assert settle(pid, "REQ-2").startswith("error:") and settle(pid, "REQ-9").startswith("error:")


def test_a_check_that_runs_no_acceptance_test_is_written_again(pid, monkeypatch):
    """The live REQ-1 kept its echo as the locked check: at the next feature start it is written again."""
    def change(p):
        p["requirements"] = [
            {"id": "REQ-1", "title": "a", "verification": "automated", "check": {"command": 'echo "would validate"'}},
            {"id": "REQ-2", "title": "b", "verification": "automated",
             "check": {"command": "cd /workspace && node --test .loopsmith/acceptance/req_2.test.mjs"}},
            {"id": "REQ-3", "title": "c", "verification": "automated", "check": {"command": "", "description": "none"}},
            {"id": "REQ-4", "title": "d", "verification": "automated"}]
    store.mutate(pid, change)
    real = store.workspace(pid) / ".loopsmith" / "acceptance" / "req_2.test.mjs"
    real.parent.mkdir(parents=True, exist_ok=True)
    real.write_text("test('REQ-2.1 lists', () => { assert.ok(false) })\n")
    written = []

    def write_check(pid, ev, req, extra=""):
        written.append(req["id"])
        (real.parent / f"{req['id']}.sh").write_text("exit 1\n")
        return {"command": f"bash .loopsmith/acceptance/{req['id']}.sh"}

    monkeypatch.setattr(acceptance, "write_check", write_check)
    for name in ("run_setup",):
        monkeypatch.setattr(acceptance, name, lambda pid: None)
    monkeypatch.setattr(acceptance.clones, "sync_checks", lambda pid: None)
    monkeypatch.setattr(acceptance.clones, "publish_checks", lambda pid, msg: None)
    monkeypatch.setattr(acceptance.runner, "phase", lambda *a, **k: None)
    monkeypatch.setattr(acceptance.runner, "step", lambda *a, **k: None)
    acceptance.ensure_checks(pid, threading.Event())
    assert written == ["REQ-1", "REQ-4"]  # not a real one, not one left empty on purpose
    assert store.load(pid)["requirements"][0]["check"]["command"] == "bash .loopsmith/acceptance/REQ-1.sh"


@pytest.fixture
def flawed(pid, monkeypatch):
    """A FastAPI project whose REQ-1 check starts the app itself (the recipe manager's REQ-4) and whose REQ-2 check
    is sound."""
    def change(p):
        p["plan"] = {"test": {"command": "python -m pytest -v"}, "run": {"start": "uvicorn src.app.main:app"},
                     "contract": ""}
        p["requirements"] = [
            {"id": "REQ-1", "title": "a", "verification": "automated", "acceptance_criteria": ["adds"],
             "fail_streak": 3, "passed_review": True,
             "check": {"command": "python -m pytest -q .loopsmith/acceptance/test_req_1.py"}},
            {"id": "REQ-2", "title": "b", "verification": "automated", "acceptance_criteria": ["lists"],
             "check": {"command": "python -m pytest -q .loopsmith/acceptance/test_req_2.py"}}]
    store.mutate(pid, change)
    acc = store.workspace(pid) / ".loopsmith" / "acceptance"
    acc.mkdir(parents=True, exist_ok=True)
    (acc / "test_req_1.py").write_text("import subprocess\nsubprocess.Popen(['python3', 'src/app/main.py'])\n"
                                       "def test_REQ_1_1_adds():\n    import requests\n"
                                       "    assert requests.get('http://localhost:8000/x').ok\n")
    (acc / "test_req_2.py").write_text("def test_REQ_2_1_lists():\n    assert False\n")
    events = []
    monkeypatch.setattr(store, "emit", lambda pid, kind, text, **k: events.append((kind, text)))
    monkeypatch.setattr(acceptance, "run_setup", lambda pid: None)
    monkeypatch.setattr(acceptance.clones, "sync_checks", lambda pid: None)
    monkeypatch.setattr(acceptance.clones, "publish_checks", lambda pid, msg: None)
    monkeypatch.setattr(acceptance.runner, "phase", lambda *a, **k: None)
    monkeypatch.setattr(acceptance.runner, "step", lambda *a, **k: None)
    return events


def test_a_check_that_cannot_pass_is_written_again_before_it_is_run(pid, flawed, monkeypatch):
    asked = []

    def write_check(pid, ev, req, extra=""):
        asked.append((req["id"], extra))
        (store.workspace(pid) / ".loopsmith/acceptance/test_req_1_again.py").write_text(
            "from src.app.main import app\n\n\ndef test_REQ_1_1_adds():\n    assert app\n")
        return {"command": "python -m pytest -q -rA .loopsmith/acceptance/test_req_1_again.py"}
    monkeypatch.setattr(acceptance, "write_check", write_check)
    acceptance.ensure_checks(pid, threading.Event())
    assert [rid for rid, _ in asked] == ["REQ-1"]  # the sound one stays
    assert "SAYS NOTHING ABOUT THE CODE" in asked[0][1] and "it starts the app itself" in asked[0][1]
    r = store.load(pid)["requirements"][0]
    assert r["check"]["command"].endswith("test_req_1_again.py") and r["fail_streak"] == 0 and not r["passed_review"]
    assert any(kind == "dispute" and "says nothing about the code as it is" in text for kind, text in flawed)
    assert any("check written again" in text for _, text in flawed)


def test_a_check_the_verifier_cannot_get_right_is_put_aside(pid, flawed, monkeypatch):
    """A check that cannot pass is never left in place: every QA round on it fails and no ticket can fix that."""
    asked = []
    monkeypatch.setattr(acceptance, "write_check", lambda pid, ev, req, extra="": asked.append(req["id"]))
    for _ in range(3):
        acceptance.ensure_checks(pid, threading.Event())
    assert asked == ["REQ-1"] * acceptance.FLAW_TRIES  # in a row, then never again
    r = store.load(pid)["requirements"][0]
    assert r["check"]["command"] == "" and "test_req_1.py` said nothing about the code" in r["check"]["description"]
    assert "it starts the app itself" in r["check"]["description"] and r["fail_streak"] == 0
    assert sum("still says nothing about the code after the verifier's run" in text for _, text in flawed) == 2
    assert any("put aside, the requirement is judged by review" in text for _, text in flawed)
    assert store.load(pid)["requirements"][1]["check"]["command"].endswith("test_req_2.py")


def test_a_check_corrected_in_its_file_counts_as_written_again(pid, flawed, monkeypatch):
    """The Verifier may keep the command and correct the file: what decides is whether the check can pass now."""
    acc = store.workspace(pid) / ".loopsmith" / "acceptance"

    def write_check(pid, ev, req, extra=""):
        (acc / "test_req_1.py").write_text("def test_REQ_1_1_adds():\n    assert False\n")
        return None  # nothing registered: the command is the same
    monkeypatch.setattr(acceptance, "write_check", write_check)
    acceptance.ensure_checks(pid, threading.Event())
    r = store.load(pid)["requirements"][0]
    assert r["check"]["command"].endswith("test_req_1.py") and r["fail_streak"] == 0 and not r["passed_review"]
    assert any("check written again" in text for _, text in flawed)
    assert not any("put aside" in text for _, text in flawed)


def test_the_check_of_a_requirement_file_is_asked_for_again_where_checks_are_next_ensured(pid, monkeypatch):
    """A requirement file's examples are binding: RecipeManager2's "Create a recipe" got no check from its Verifier
    and was left to the review for good. One the user typed into the project may still be."""
    def filed(p):
        p["requirements"] = [{"id": "REQ-1", "title": "typed", "verification": "automated"},
                             {"id": "REQ-2", "title": "a file", "verification": "automated", "file": "cook/scale"}]
    store.mutate(pid, filed)
    asked = []
    monkeypatch.setattr(acceptance, "write_check", lambda pid, ev, req, extra="": asked.append(req["id"]))
    monkeypatch.setattr(acceptance, "run_setup", lambda pid: None)
    for _ in range(5):
        acceptance.ensure_checks(pid, threading.Event())
    assert asked == ["REQ-1"] + ["REQ-2"] * acceptance.CHECK_TRIES
    typed, of_file = store.load(pid)["requirements"]
    assert typed["check"] == {"command": "", "description": "no automated check"}
    assert of_file["check"] == {"command": "", "description": "no automated check", "tries": acceptance.CHECK_TRIES}


def test_a_new_check_that_cannot_pass_is_not_taken(pid, flawed, monkeypatch):
    acceptance.set_req(pid, "REQ-2", check=None)
    acc = store.workspace(pid) / ".loopsmith" / "acceptance"
    (acc / "req_2.test.mjs").write_text("import { execSync } from 'node:child_process'\n"
                                        "execSync('python3 src/app/main.py')\n"
                                        "test('REQ-2.1 lists', async () => { await fetch('http://localhost:8000') })\n")

    def write_check(pid, ev, req, extra=""):
        return ({"command": "node --test .loopsmith/acceptance/req_2.test.mjs"} if req["id"] == "REQ-2"
                else {"command": "python -m pytest -q .loopsmith/acceptance/test_req_2.py"})
    monkeypatch.setattr(acceptance, "write_check", write_check)
    acceptance.ensure_checks(pid, threading.Event(), only={"REQ-2"})
    r = store.load(pid)["requirements"][1]
    assert r["check"] == {"command": "", "description": "no automated check"}
    assert any("REQ-2: the new check says nothing about the code" in text and "it starts the app itself" in text
               for _, text in flawed)


def test_requirements_outside_the_scope_keep_their_checks(pid, flawed, monkeypatch):
    asked = []
    monkeypatch.setattr(acceptance, "write_check", lambda pid, ev, req, extra="": asked.append(req["id"]))
    acceptance.ensure_checks(pid, threading.Event(), only={"REQ-2"})
    assert asked == []


def test_two_lanes_do_not_write_the_same_check_again_at_once(pid, flawed, monkeypatch):
    """Features run side by side and each verifies the requirements of the features before it."""
    import time
    acc = store.workspace(pid) / ".loopsmith" / "acceptance"
    asked = []

    def write_check(pid, ev, req, extra=""):
        asked.append(req["id"])
        time.sleep(0.2)  # the Verifier's run
        (acc / "test_req_1.py").write_text("def test_REQ_1_1_adds():\n    assert False\n")
    monkeypatch.setattr(acceptance, "write_check", write_check)
    lanes = [threading.Thread(target=acceptance.ensure_checks, args=(pid, threading.Event())) for _ in range(3)]
    for t in lanes:
        t.start()
    for t in lanes:
        t.join(10)
    assert asked == ["REQ-1"] and sum("check written again" in text for _, text in flawed) == 1


def test_a_check_is_not_held_to_criteria_a_later_feature_delivers(pid, flawed, monkeypatch):
    acc = store.workspace(pid) / ".loopsmith" / "acceptance"
    (acc / "test_req_2.py").write_text("def test_REQ_2_1_lists():\n    assert False\n")

    def change(p):
        p["requirements"][1]["acceptance_criteria"] = ["lists", "exports"]  # REQ-2.2 has no test
    store.mutate(pid, change)
    p = store.load(pid)
    p["plan"]["features"] = [{"id": "F1", "status": "active", "requirements": ["REQ-2"]},
                             {"id": "F2", "status": "todo", "requirements": [], "criteria": ["REQ-2.2"]}]
    req = p["requirements"][1]
    main = store.workspace(pid)
    monkeypatch.setattr(store, "workspace", lambda pid: main)  # a lane's clone has the same locked checks
    assert "REQ-2.2" in acceptance.flaws(pid, p, req)[0]  # the whole project: every criterion needs its test
    with store.in_feature(pid, "F1"):
        assert acceptance.flaws(pid, p, req) == []  # F2 delivers REQ-2.2: missing only once F2 runs
    with store.in_feature(pid, "F2"):
        assert "REQ-2.2" in acceptance.flaws(pid, p, req)[0]


def test_a_check_that_only_reads_its_test_files_is_written_anew(pid, flawed, monkeypatch):
    counted = 'grep -c "REQ-2" .loopsmith/acceptance/test_req_2.py | grep -q 1'
    acceptance.set_req(pid, "REQ-2", check={"command": counted})
    asked = []
    good = {"command": "python -m pytest -q .loopsmith/acceptance/test_req_2.py"}
    monkeypatch.setattr(acceptance, "write_check", lambda pid, ev, req, extra="": asked.append(req["id"]) or good)
    acceptance.ensure_checks(pid, threading.Event(), only={"REQ-2"})
    assert asked == ["REQ-2"] and store.load(pid)["requirements"][1]["check"] == good


def test_checks_written_again_in_a_row_all_keep_their_files(pid, monkeypatch):
    """Six checks were written again one after the other. The sync before each replaced the workspace's checks with
    the locked copy, and nothing had published the check written just before: five commands were left without their
    file."""
    def change(p):
        p["plan"] = {"test": {"command": "python -m pytest -v"}, "contract": ""}
        p["requirements"] = [
            {"id": f"REQ-{n}", "title": "t", "verification": "automated", "acceptance_criteria": ["works"],
             "check": {"command": f"node --test .loopsmith/acceptance/req_{n}.test.mjs"}} for n in (1, 2, 3)]
        p["requirements"].append({"id": "REQ-4", "title": "new", "verification": "automated",
                                  "acceptance_criteria": ["works"]})
    store.mutate(pid, change)
    ws = store.workspace(pid)
    acc = ws / ".loopsmith" / "acceptance"
    acc.mkdir(parents=True, exist_ok=True)
    (ws / "pyproject.toml").write_text("[project]\nname = 'x'\n")
    for n in (1, 2, 3):
        (acc / f"req_{n}.test.mjs").write_text(f"test('REQ-{n}.1 works', () => {{}})\n")
    clones.publish_checks(pid, "acceptance checks")  # the locked copy: three node checks in a pytest project

    def write_check(pid, ev, req, extra=""):
        n = req["id"].split("-")[1]
        (acc / f"test_req_{n}.py").write_text(f"def test_REQ_{n}_1_works():\n    assert False\n")
        return {"command": f"python -m pytest -q .loopsmith/acceptance/test_req_{n}.py"}
    monkeypatch.setattr(acceptance, "write_check", write_check)
    monkeypatch.setattr(acceptance, "run_setup", lambda pid: None)
    monkeypatch.setattr(acceptance.runner, "phase", lambda *a, **k: None)
    monkeypatch.setattr(acceptance.runner, "step", lambda *a, **k: None)
    acceptance.ensure_checks(pid, threading.Event())
    p = store.load(pid)
    for n, req in zip((1, 2, 3, 4), p["requirements"], strict=True):
        assert req["check"]["command"].endswith(f"test_req_{n}.py")
        assert (acc / f"test_req_{n}.py").exists() and (clones.checks_dir(pid) / f"test_req_{n}.py").exists(), n
        assert acceptance.flaws(pid, p, req) == []
    assert clones.sync_checks(pid) is False  # nothing left to lose


def test_a_check_whose_test_file_is_gone_is_written_again(pid, flawed, monkeypatch):
    """What the lost files left behind: `pytest .loopsmith/acceptance/test_req_2.py`, and no such file."""
    acc = store.workspace(pid) / ".loopsmith" / "acceptance"
    (acc / "test_req_2.py").unlink()
    req = store.load(pid)["requirements"][1]
    assert "test_req_2.py does not exist" in acceptance.flaws(pid, store.load(pid), req)[0]
    told = []

    def write_check(pid, ev, req, extra=""):
        told.append(extra)
        (acc / "test_req_2.py").write_text("def test_REQ_2_1_lists():\n    assert False\n")
        return None  # the same command, its file is back

    monkeypatch.setattr(acceptance, "write_check", write_check)
    acceptance.ensure_checks(pid, threading.Event(), only={"REQ-2"})
    assert len(told) == 1 and "does not exist" in told[0]
    again = "REQ-2: check written again: `python -m pytest -q .loopsmith/acceptance/test_req_2.py`"
    assert ("dispute", again) in flawed


def unbuilt_project(pid, monkeypatch, passed=True):
    """REQ-1 with one ticket nobody started; `ran`: the commands tried as a QA round runs them."""
    from app.loop import verify
    from app.project import tickets
    p = store.load(pid)
    t = tickets.add(p, "F1", "build it", "task", requirements=["REQ-1"])
    store.save(p)
    ran = []

    def run_check(ws, req, later=None, plan=None):
        ran.append(req["check"]["command"])
        return {"exit": 0 if passed else 1, "passed": passed, "summary": "2/2 criteria passed", "output": ""}
    monkeypatch.setattr(verify, "run_check", run_check)
    return t["id"], ran


def test_a_check_that_passes_before_its_code_exists_is_not_registered(pid, monkeypatch):
    """The Verifier wrote REQ-3's check again with the feature missing, saw twelve tests pass and registered it."""
    tid, ran = unbuilt_project(pid, monkeypatch)
    said = []
    monkeypatch.setattr(store, "emit", lambda pid, kind, text, **k: said.append(text))
    req = store.load(pid)["requirements"][0]
    why = acceptance.passes_unbuilt(pid, req, "python -m pytest -q .loopsmith/acceptance/test_req_1.py")
    assert why.startswith("error: not registered yet") and "PASSES in full (2/2 criteria passed)" in why
    assert f"although {tid} is not started: REQ-1 is not built yet" in why and "call register_check again" in why
    assert "again with the same command and files" in why  # the way on when another ticket built it already
    assert ran == ["python -m pytest -q .loopsmith/acceptance/test_req_1.py"]
    assert any("passes in full although" in text for text in said)


def test_a_check_that_fails_now_or_whose_tickets_are_in_work_is_taken(pid, monkeypatch):
    from app.project import tickets
    tid, ran = unbuilt_project(pid, monkeypatch, passed=False)
    req = store.load(pid)["requirements"][0]
    assert acceptance.passes_unbuilt(pid, req, "pytest x") == "" and ran == ["pytest x"]
    tid, ran = unbuilt_project(pid, monkeypatch, passed=True)
    # every ticket of it is in work, done, sent back by QA or a bug: the code may be all there, nothing is tried
    for t in tickets.all_(store.load(pid)):
        store.mutate(pid, lambda p, t=t: tickets.get(p, t["id"]).update(status="in_progress", attempts=1))
    assert acceptance.unstarted(store.load(pid), "REQ-1") == []
    assert acceptance.passes_unbuilt(pid, req, "pytest x") == "" and ran == []
    store.mutate(pid, lambda p: tickets.get(p, tid).update(status="backlog", attempts=0, reopens=1))
    assert acceptance.unstarted(store.load(pid), "REQ-1") == []


def test_a_try_that_dies_is_no_refusal(pid, monkeypatch):
    from app.loop import verify
    unbuilt_project(pid, monkeypatch)
    said = []
    monkeypatch.setattr(store, "emit", lambda pid, kind, text, **k: said.append(text))

    def dies(ws, req, later=None, plan=None):
        raise RuntimeError("no sandbox")
    monkeypatch.setattr(verify, "run_check", dies)
    assert acceptance.passes_unbuilt(pid, store.load(pid)["requirements"][0], "pytest x") == ""
    assert any("could not be tried" in text for text in said)


def test_a_ticket_for_what_a_later_feature_delivers_does_not_make_the_check_too_early(pid):
    """The mock build's REQ-1: its check passed REQ-1.1, which was built, and the ticket nobody had started was the
    one for REQ-1.2 in a later feature."""
    from app.project import tickets
    p = store.load(pid)
    named = tickets.add(p, "F2", "the later part", "task", requirements=["REQ-1"], criteria=["REQ-1.2"])
    plain = tickets.add(p, "F2", "no criteria named", "task", requirements=["REQ-1"])
    own = tickets.add(p, "F1", "this feature's part", "task", requirements=["REQ-1"])
    store.save(p)
    p = store.load(pid)
    assert acceptance.unstarted(p, "REQ-1") == [named["id"], plain["id"], own["id"]]  # all of it is held
    assert acceptance.unstarted(p, "REQ-1", {"REQ-1.2"}, "F1") == [own["id"]]
    assert acceptance.unstarted(p, "REQ-1", {"REQ-1.3"}, "F1") == [named["id"], own["id"]]


def test_the_checks_run_on_the_database_a_fresh_checkout_has(pid, monkeypatch):
    """The recipe manager's vendor bug passed its gate in its own clone on the tables its unit tests had left in
    recipes.db; the app itself never created them, and every merge failed."""
    said = []
    monkeypatch.setattr(store, "emit", lambda pid, kind, text, **k: said.append(text))
    monkeypatch.setattr(acceptance.deps, "install", lambda ws: None)
    ws = store.workspace(pid)
    gitrepo.init(ws)
    gitrepo.commit(ws, {".gitignore": "*.db\n", "seed.sqlite": "committed"}, "start")
    (ws / "recipes.db").write_text("tables of an earlier run")
    setup = "test ! -e recipes.db && touch made_by_setup.db"
    store.mutate(pid, lambda p: p.update(plan={"setup_command": setup, "contract": ""}))
    acceptance.run_setup(pid)
    assert not (ws / "recipes.db").exists() and (ws / "seed.sqlite").exists()
    assert (ws / "made_by_setup.db").exists()  # the setup runs after it: what it makes is there for the checks
    assert any("recipes.db removed before the checks run" in t for t in said)
