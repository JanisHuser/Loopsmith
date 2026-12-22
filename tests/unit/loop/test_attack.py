"""The attack before delivery: replay, hunt, confirm, judge. The arena and the agents are scripted."""
import threading
from contextlib import contextmanager

import pytest

from app.core import store
from app.loop import actions, attack, features, pipeline, ticket_qa, verify
from app.project import exploits, ticket_failures, tickets
from app.workspace import arena
from app.workspace.arena import Shot

FINDING = {"title": "IDOR", "severity": "high", "script": "idor", "impact": "leak", "breaks": "REQ-1", "fix": "",
           "output": "x"}
EV = threading.Event


@pytest.fixture
def pid(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path / "projects")
    p = store.create_project("api", "notes")
    p["attack_plan"] = {"methods": ["access"], "target": {}}
    p["requirements"] = [{"id": "REQ-1", "title": "notes", "description": "", "acceptance_criteria": []}]
    p["plan"] = {"stack": "py", "contract": "c", "tasks": [], "run": {"start": "serve"},
                 "features": [{"id": "F1", "goal": "a", "requirements": ["REQ-1"], "status": "active"}]}
    store.save(p)
    write(p["id"], "v1")
    return p["id"]


def write(pid, text):
    (store.workspace(pid) / "app.py").write_text(text)


@pytest.fixture
def world(monkeypatch):
    """One attack method, so one hunt per attack. works: the scripts that work now; finds: what each hunt
    reports; why: the judge's dismissal."""
    w = {"works": set(), "finds": [], "why": "", "opened": 0, "hunts": 0, "judged": [], "tool": "finish"}

    class FakeArena:
        def fire(self, script):
            return Shot(script in w["works"], "out", canary=script in w.get("canary", set()))

    @contextmanager
    def opened(pid, target=None):
        w["opened"] += 1
        w.setdefault("targets", []).append(target)
        if w.get("unavailable"):
            raise arena.Unavailable("sandboxes are off")
        yield FakeArena()

    class FakeExploiter:
        terminal = "finish"

        def __init__(self, pid, a, method, earlier, **kw):
            self.method, self.found = method, []
            w.setdefault("methods", []).append((method, len(earlier)))

        def run(self):
            w["hunts"] += 1
            self.found = [{**f, "method": self.method} for f in (w["finds"].pop(0) if w["finds"] else [])]
            return {"tool": w["tool"], "result": "tried ids"}

    class FakeJudge:
        def __init__(self, pid, finding, tries=0, **kw):
            w["judged"].append((finding["title"], tries))

        def dismissal(self):
            return w["why"]
    monkeypatch.setattr(attack.arena, "opened", opened)
    monkeypatch.setattr(attack, "Exploiter", FakeExploiter)
    monkeypatch.setattr(attack, "ExploitJudge", FakeJudge)
    return w


def test_code_that_holds_passes_and_is_not_attacked_twice(pid, world):
    assert attack.check(pid, EV()) == [] and world["hunts"] == 1
    assert store.load(pid)["attacks"]["main"]["status"] == "clean"
    assert attack.check(pid, EV()) == [] and world["hunts"] == 1
    write(pid, "v2")
    attack.check(pid, EV())
    assert world["hunts"] == 2


def test_a_finding_blocks_until_its_script_fails(pid, world):
    world.update(works={"idor"}, finds=[[FINDING]])
    assert [x["id"] for x in attack.check(pid, EV())] == ["X-1"]
    assert world["opened"] == 2  # confirmed in an arena of its own
    assert len(attack.check(pid, EV())) == 1 and world["hunts"] == 1  # still works: nothing new is looked for
    world["works"] = set()
    write(pid, "fixed")
    assert attack.check(pid, EV()) == []
    assert store.load(pid)["exploits"][0]["status"] == "fixed"


def test_a_feature_is_not_delivered_with_the_weak_spot_found_in_a_parallel_one(pid, world, monkeypatch):
    store.mutate(pid, lambda p: exploits.add(p, FINDING, "F3", "medium"))
    monkeypatch.setattr(attack.store, "lane", lambda pid: "F1")
    monkeypatch.setattr(attack.store, "git_commit", lambda *a: None)
    monkeypatch.setattr(attack.treeguard, "code_state", lambda ws: "")
    world["works"] = {"idor"}
    assert [(x["id"], x["feature"]) for x in attack.check(pid, EV())] == [("X-2", "F1")]
    world["works"] = set()
    assert attack.check(pid, EV()) == []
    assert [x["status"] for x in store.load(pid)["exploits"]] == ["open", "fixed"]  # F3 still has it


def stages(pid, where="main"):
    return {m: x["stage"] for m, x in store.load(pid)["attacks"][where]["lanes"].items()}


def test_every_method_is_a_lane_of_its_own(pid, world):
    actions.set_attack_plan(pid, ["leaks", "access", "logic"], {})
    world.update(works={"idor"}, finds=[[FINDING], [{**FINDING, "script": "no", "title": "gone"}]])
    assert len(attack.check(pid, EV())) == 1
    assert world["methods"] == [("access", 0), ("logic", 1), ("leaks", 2)]  # each knows what the others found
    assert stages(pid) == {"access": "exploited", "logic": "clean", "leaks": "clean"}  # "gone" was not confirmed
    assert store.load(pid)["exploits"][0]["method"] == "access"


def test_lanes_do_not_go_on_running_when_the_attack_ends_early(pid, world):
    world["tool"] = "gave up"
    attack.check(pid, EV())
    assert stages(pid) == {"access": "incomplete"} and store.load(pid)["attacks"]["main"]["status"] == "incomplete"
    world.update(tool="finish")
    ev = EV()
    monkey = attack.Exploiter.run
    attack.Exploiter.run = lambda self: ev.set() or monkey(self)
    with pytest.raises(attack.runner.Stopped):
        attack.check(pid, ev)
    assert stages(pid) == {"access": "incomplete"}


def test_code_that_held_is_attacked_again_when_the_target_or_the_methods_change(pid, world):
    attack.check(pid, EV())
    actions.set_attack_plan(pid, ["access"], {"name": "admin", "start": "admin"})
    attack.check(pid, EV())
    assert world["hunts"] == 2 and world["targets"][-1]["start"] == "admin"


def test_an_exploit_is_fired_at_the_target_it_was_proved_against(pid, world):
    old = {"name": "admin", "setup": "", "start": "admin", "ready": "", "contract": ""}
    store.mutate(pid, lambda p: exploits.add(p, {**FINDING, "target": old}, "", "medium"))
    world["works"] = {"idor"}
    assert len(attack.check(pid, EV())) == 1 and old in world["targets"]
    world["works"] = set()
    assert attack.retest(pid, EV(), "X-1") == "" and world["targets"][-1] == old


def test_what_fails_in_a_fresh_arena_is_dropped_and_no_defect_does_not_block(pid, world):
    world["finds"] = [[FINDING]]
    assert attack.check(pid, EV()) == [] and not store.load(pid).get("exploits") and world["judged"] == []
    write(pid, "v2")
    world.update(works={"idor"}, finds=[[FINDING]], why="REQ-1 asks for it")
    assert attack.check(pid, EV()) == []
    assert store.load(pid)["exploits"][0]["status"] == "dismissed"


def test_the_search_for_new_exploits_comes_to_an_end(pid, world, monkeypatch):
    monkeypatch.setenv("EXPLOITER_MAX_HUNTS", "2")
    for i in range(2):
        world.update(works={f"s{i}"}, finds=[[{**FINDING, "script": f"s{i}", "title": f"t{i}"}]])
        write(pid, f"round {i}")
        assert len(attack.check(pid, EV())) == 1
    world["works"] = set()
    write(pid, "all fixed")
    world["finds"] = [[FINDING]]
    assert attack.check(pid, EV()) == [] and world["hunts"] == 2


def test_an_app_that_cannot_be_attacked_is_reported_never_passed(pid, world):
    world["unavailable"] = True
    assert attack.check(pid, EV()) == []
    rec = store.load(pid)["attacks"]["main"]
    assert rec["status"] == "unavailable" and "sandboxes are off" in rec["detail"]
    world["unavailable"] = False
    attack.check(pid, EV())
    assert world["hunts"] == 1  # the same code is attacked once it can be


def test_an_unfinished_hunt_is_not_clean(pid, world):
    world["tool"] = None
    attack.check(pid, EV())
    assert store.load(pid)["attacks"]["main"]["status"] == "incomplete"


@pytest.mark.parametrize("mode, lane, hunts", [("off", "", 0), ("final", "F1", 0), ("final", "", 1),
                                               ("features", "F1", 1)])
def test_the_setting_says_what_is_attacked(pid, world, monkeypatch, mode, lane, hunts):
    monkeypatch.setenv("EXPLOITER", mode)
    monkeypatch.setattr(attack.store, "lane", lambda pid: lane)
    attack.check(pid, EV())
    assert world["hunts"] == hunts


def test_the_projects_own_choice_wins_over_the_setting(pid, world, monkeypatch):
    actions.set_exploiter(pid, "off")
    attack.check(pid, EV())
    assert world["hunts"] == 0
    monkeypatch.setenv("EXPLOITER", "off")
    actions.set_exploiter(pid, "features")
    attack.check(pid, EV())
    assert world["hunts"] == 1


def test_an_audit_keeps_looking_although_known_exploits_work(pid, world):
    world.update(works={"idor", "two"}, finds=[[FINDING], [{**FINDING, "script": "two", "title": "other"}]])
    attack.check(pid, EV(), audit=True)
    assert len(attack.check(pid, EV(), audit=True)) == 2 and world["hunts"] == 2


def test_a_finding_nobody_can_fix_is_judged_again(pid, world):
    world["works"] = {"idor"}
    store.mutate(pid, lambda p: exploits.add(p, FINDING, "", "medium"))
    world["why"] = "fixing it would break REQ-1"
    assert "Exploit X-1 still works" in attack.retest(pid, EV(), "X-1")
    assert attack.retest(pid, EV(), "X-1") and world["judged"] == []
    assert attack.retest(pid, EV(), "X-1") == "" and world["judged"] == [("IDOR", 2)]
    assert store.load(pid)["exploits"][0]["status"] == "dismissed"


def test_ticket_qa_fires_the_exploit_again(pid, world, monkeypatch):
    def prepare(p):
        x = exploits.add(p, FINDING, "F1", "medium")
        return tickets.file_bug(p, "F1", exploits.key(x), exploits.title(x), exploits.instruction(x), [], "QA")["id"]
    tid = store.mutate(pid, prepare)
    monkeypatch.setattr(verify, "verify", lambda *a, **k: ([], {}))

    class Passes:
        def __init__(self, *a, **k):
            pass

        def verdict(self):
            return {"passed": True}
    monkeypatch.setattr(ticket_qa, "TicketQA", Passes)
    world["works"] = {"idor"}
    passed, findings = ticket_qa.check(pid, EV(), tid, [])
    assert not passed and "X-1 still works" in findings[0]
    assert ticket_failures.failure_keys(findings[0]) == ["attack:X-1"]
    world["works"] = set()
    assert ticket_qa.check(pid, EV(), tid, []) == (True, [])


def test_send_back_files_one_bug_per_exploit(pid):
    x = store.mutate(pid, lambda p: exploits.add(p, FINDING, "F1", "medium"))
    out = features.send_back(pid, EV(), "F1", [], [], {}, "F1 QA round 1", [x])
    t = tickets.get(store.load(pid), out[0])
    assert (t["key"], t["title"], t["type"], t["priority"]) == ("attack:X-1", "X-1 (high): IDOR", "bug", "A")


def test_dismissing_cancels_the_open_ticket(pid):
    x = store.mutate(pid, lambda p: exploits.add(p, FINDING, "F1", "medium"))
    tid = features.send_back(pid, EV(), "F1", [], [], {}, "QA", [x])[0]
    actions.dismiss_exploit(pid, "X-1", "accepted")
    p = store.load(pid)
    assert tickets.get(p, tid)["status"] == "cancelled" and exploits.open_(p) == []


def test_the_project_is_not_delivered_while_an_exploit_works(pid, world, monkeypatch):
    world.update(works={"idor"}, finds=[[FINDING]])
    store.update(pid, iteration=1, max_iterations=1)
    monkeypatch.setattr(verify, "verify", lambda *a, **k: ([{"id": "REQ-1", "passed": True}], {}))
    monkeypatch.setattr(pipeline, "between_iterations", lambda *a, **k: False)
    monkeypatch.setattr(pipeline.delivery, "deliver", lambda *a: pytest.fail("delivered an exploitable app"))
    pipeline.harden(pid, EV())
    p = store.load(pid)
    assert p["status"] == "needs_attention" and "X-1" in p["phase_detail"]
    assert "X-1" in (store.lsdir(pid) / "REPORT.md").read_text()

def test_a_captured_honeytoken_is_a_defect_without_the_judge(pid, world):
    world.update(works={"idor"}, canary={"idor"}, finds=[[FINDING]])
    xs = attack.check(pid, EV())
    assert xs and xs[0]["honeytoken"] is True and xs[0]["status"] == "open"
    assert world["judged"] == []  # a live canary is proof enough; the judge is skipped
