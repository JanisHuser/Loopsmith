import re
import threading

import pytest

from app.workspace import branches
from app.core import config, store
from app.loop import pipeline, sprints
from app.loop import acceptance
from app.loop import actions
from app.loop import build
from app.agents import builder as builder_agent
from app.loop import fixing
from app.agents import scrum_master
from app.loop import verify

REQS = ["REQ-1", "REQ-2", "REQ-3", "REQ-4"]


def plan(**kw):
    return {"stack": "py", "contract": "c", "tasks": kw.get("tasks", []), "sprints": kw.get("sprints")}


def test_normalize_puts_architecture_first_and_renumbers():
    p = plan(sprints=[{"id": "A", "goal": "Parsing", "requirements": ["REQ-2"]},
                      {"id": "S0", "goal": "Architecture: skeleton", "requirements": ["REQ-1"]},
                      {"id": "B", "goal": "Output", "requirements": ["REQ-1", "REQ-3", "REQ-4"]}],
             tasks=[{"title": "x", "sprint": "B", "requirements": ["REQ-3"]},
                    {"title": "skel", "sprint": "S0", "requirements": []},
                    {"title": "parse", "sprint": "A", "requirements": ["REQ-2"]}])
    sprints.normalize(p, REQS)
    assert [s["id"] for s in p["sprints"]] == ["S0", "S1", "S2"]
    assert p["sprints"][0]["requirements"] == []  # the architecture sprint serves no requirement
    assert p["sprints"][1]["requirements"] == ["REQ-2"]
    assert p["sprints"][2]["requirements"] == ["REQ-1", "REQ-3", "REQ-4"]
    assert [(t["id"], t["title"], t["sprint"]) for t in p["tasks"]] == [
        ("T1", "skel", "S0"), ("T2", "parse", "S1"), ("T3", "x", "S2")]
    assert all(s["status"] == "todo" and s["carried"] == [] for s in p["sprints"])
    assert all("_old" not in s for s in p["sprints"])


def test_normalize_drops_unknown_and_duplicate_requirements_and_collects_the_rest():
    p = plan(sprints=[{"id": "S1", "goal": "a", "requirements": ["REQ-1", "REQ-9"]},
                      {"id": "S2", "goal": "b", "requirements": ["REQ-1"]}])
    sprints.normalize(p, REQS)
    goals = [(s["goal"], s["requirements"]) for s in p["sprints"]]
    assert goals[1] == ("a", ["REQ-1"])
    assert goals[-1] == ("Remaining requirements", ["REQ-2", "REQ-3", "REQ-4"])
    assert len(goals) == 3  # the sprint left without requirements is dropped


def test_normalize_gives_every_sprint_a_task_and_infers_unknown_task_sprints():
    p = plan(sprints=[{"id": "S1", "goal": "a", "requirements": ["REQ-1"]},
                      {"id": "S2", "goal": "b", "requirements": REQS[1:]}],
             tasks=[{"title": "late", "sprint": "S9", "requirements": ["REQ-1", "REQ-3"]}])
    sprints.normalize(p, REQS)
    by_sprint = {s["id"]: [t["title"] for t in p["tasks"] if t["sprint"] == s["id"]] for s in p["sprints"]}
    assert by_sprint == {"S0": ["Build the architecture skeleton"], "S1": ["Implement: a"], "S2": ["late"]}


def test_assign_new_requirements_get_a_final_sprint():
    p = plan(sprints=[{"id": "S1", "goal": "a", "requirements": REQS}])
    sprints.normalize(p, REQS)
    assert sprints.assign_new(p, [*REQS, "REQ-5"]) == ["REQ-5"]
    assert p["sprints"][-1]["requirements"] == ["REQ-5"] and p["tasks"][-1]["sprint"] == p["sprints"][-1]["id"]
    assert sprints.assign_new(p, [*REQS, "REQ-5"]) == []


def test_scope_covers_this_and_earlier_sprints():
    p = plan(sprints=[{"id": "S1", "goal": "a", "requirements": ["REQ-1"]},
                      {"id": "S2", "goal": "b", "requirements": ["REQ-2", "REQ-3", "REQ-4"]}])
    sprints.normalize(p, REQS)
    assert sprints.scope(p, p["sprints"][0]) == set()
    assert sprints.scope(p, p["sprints"][1]) == {"REQ-1"}
    assert sprints.scope(p, p["sprints"][2]) == set(REQS)


def test_task_instructions_differ_for_architecture_and_features():
    p = plan(sprints=[{"id": "S1", "goal": "Parsing", "requirements": REQS}])
    sprints.normalize(p, REQS)
    arch = sprints.task_instruction(p, p["sprints"][0], "TICKET TKT-1 (task): skeleton")
    feat = sprints.task_instruction(p, p["sprints"][1], "TICKET TKT-2 (story): parse")
    assert "ARCHITECTURE SPRINT" in arch and "not implemented yet" in arch and "S1: Parsing" in arch
    assert "TICKET TKT-1" in arch
    assert feat.startswith("SPRINT S1 of 1: Parsing") and "earlier sprints" in feat and "TICKET TKT-2" in feat


# --------------------------------------------------------------------------- driver (pipeline calls scripted)
@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("sprinty", "test")
    p["requirements"] = [{"id": r, "title": r, "description": "", "acceptance_criteria": [],
                          "verification": "automated", "priority": "must",
                          "check": {"command": f"bash {r}.sh"}} for r in REQS[:2]]
    p["plan"] = plan(sprints=[{"id": "S1", "goal": "a", "requirements": ["REQ-1", "REQ-2"]}])
    sprints.normalize(p["plan"], REQS[:2])
    store.save(p)
    return p["id"]


def scripted_verify(monkeypatch, rounds):
    """Each verify call pops the next list of failing requirement ids."""
    calls, fixes = [], []

    def fake_verify(pid, stop_ev, scope=None, smoke_blocks=True, label=""):
        assert smoke_blocks is False  # sprints never let the smoke test block
        assert re.fullmatch(r"S\d+ r\d+", label)  # the matrix column of a sprint QA round
        failing = rounds.pop(0)
        calls.append(scope)
        return [{"id": r, "passed": r not in failing, "check": {"exit": 1, "output": "boom"} if r in failing
                 else None, "verdict": None} for r in sorted(scope)], {}

    monkeypatch.setattr(verify, "verify", fake_verify)
    def fix(pid, ev, n, failing, blocked, gates, stalled, on_item=None):
        fixes.append((n, [r["id"] for r in failing]))
        for item in fixing.fix_items(store.load(pid), failing, blocked, gates, stalled):
            assert on_item(item, "start").startswith("TICKET TKT-")
            on_item(item, "done", {"report": {"summary": f"fixed {item['key']}"}})

    monkeypatch.setattr(fixing, "fix_iteration", fix)
    return calls, fixes


def test_sprint_is_done_when_its_requirements_pass(project, monkeypatch):
    calls, fixes = scripted_verify(monkeypatch, [["REQ-2"], []])
    sprints._verify_fix(project, threading.Event(), "S1", "Sprint S1")
    p = store.load(project)
    s = p["plan"]["sprints"][1]
    assert (s["status"], s["rounds"], s["carried"]) == ("done", 2, [])
    assert calls == [{"REQ-1", "REQ-2"}] * 2 and fixes == [(1, ["REQ-2"])]
    bug = p["tickets"][0]  # QA filed a bug for REQ-2 and closed it once it passed
    assert (bug["type"], bug["key"], bug["status"], bug["created_by"]) == ("bug", "REQ-2", "done", "qa")
    assert bug["comments"][-1]["text"] == "Report: fixed REQ-2" and bug["comments"][-1]["kind"] == "report"


def test_sprint_carries_over_after_its_budget(project, monkeypatch):
    monkeypatch.setenv("SPRINT_ON_FAIL", "carry_over")
    monkeypatch.setenv("SPRINT_MAX_ITERATIONS", "2")
    _, fixes = scripted_verify(monkeypatch, [["REQ-2"], ["REQ-2"]])
    sprints._verify_fix(project, threading.Event(), "S1", "Sprint S1")
    p = store.load(project)
    s = p["plan"]["sprints"][1]
    assert (s["status"], s["carried"]) == ("carried", ["REQ-2"]) and len(fixes) == 1
    assert [(t["key"], t["status"]) for t in p["tickets"]] == [("REQ-2", "failed")]  # one bug, reopened, failed


def test_run_builds_sprints_in_order_on_sprint_branches(project, monkeypatch):
    built = []

    def builder(pid, stop_ev, role, instruction, focus=None, squash=None, ref=None):
        sid = "S0" if "ARCHITECTURE" in instruction else "S1"
        (store.workspace(pid) / f"{sid}.txt").write_text(sid)
        built.append((role, branches.current_branch(store.workspace(pid))))
        store.git_commit(pid, role)
        return {"ok": True, "result": f"built {sid}"}

    monkeypatch.setattr(build, "run_builder", builder)
    monkeypatch.setattr(acceptance, "ensure_checks", lambda *a, **k: None)
    monkeypatch.setattr(scrum_master, "run_agent", lambda *a, **k: {"result": "use the plan"})
    scripted_verify(monkeypatch, [[], []])
    pipeline.to_development(project)
    sprints.run(project, threading.Event())
    p = store.load(project)
    assert built == [("builder:TKT-1", "sprint-0"), ("builder:TKT-2", "sprint-1")]
    assert [(t["sprint"], t["status"]) for t in p["tickets"]] == [("S0", "done"), ("S1", "done")]
    assert [s["status"] for s in p["plan"]["sprints"]] == ["done", "done"]
    assert p["built"] and p["max_iterations"] == p["iteration"] + config.MAX_ITERATIONS
    ws = store.workspace(project)
    assert branches.current_branch(ws) == "development" and (ws / "S1.txt").exists()


def test_a_ticket_whose_worker_does_not_finish_is_retried_then_failed(project, monkeypatch):
    runs = []

    def builder(pid, stop_ev, role, instruction, focus=None, squash=None, ref=None):
        runs.append(role)
        return {"ok": False, "result": "step limit (60) reached"}

    monkeypatch.setattr(build, "run_builder", builder)
    monkeypatch.setenv("TASK_MAX_RETRIES", "1")
    p = store.load(project)
    from app.project import tickets
    tickets.add(p, "S1", "hard one", "story", requirements=["REQ-1"])
    store.save(p)
    pipeline.to_development(project)
    sprints._build(project, threading.Event(), p["plan"]["sprints"][1], "Sprint S1")
    t = store.load(project)["tickets"][0]
    assert runs == ["builder:TKT-1"] * 2 and t["status"] == "failed" and t["attempts"] == 2


def test_a_worker_question_leaves_the_ticket_blocked(project, monkeypatch):
    from app.project import clarify, tickets

    def builder(pid, stop_ev, role, instruction, focus=None, squash=None, ref=None):
        p = store.load(pid)
        clarify.ask(p, ref[0], ref[1], "Which rounding?", role)
        store.save(p)
        return {"ok": True, "result": "asked", "report": {"summary": "asked"}}

    monkeypatch.setattr(build, "run_builder", builder)
    p = store.load(project)
    tickets.add(p, "S1", "rounding", "story", requirements=["REQ-1"])
    store.save(p)
    pipeline.to_development(project)
    sprints._build(project, threading.Event(), p["plan"]["sprints"][1], "Sprint S1")
    p = store.load(project)
    assert p["tickets"][0]["status"] == "blocked" and p["clarifications"][0]["status"] == "open"


def test_a_failing_sprint_stops_the_loop_and_resumes_with_a_fresh_budget(project, monkeypatch):
    monkeypatch.setenv("SPRINT_MAX_ITERATIONS", "2")
    calls, fixes = scripted_verify(monkeypatch, [["REQ-2"], ["REQ-2"], ["REQ-2"], []])
    sprints._save_sprint(project, "S1", status="active")  # as _run_sprint does
    assert sprints._verify_fix(project, threading.Event(), "S1", "Sprint S1") is False
    p = store.load(project)
    s = p["plan"]["sprints"][1]
    assert (s["status"], s["rounds"]) == ("active", 2) and p["status"] == "needs_attention"
    assert "Sprint S1 fails QA after 2 round(s): REQ-2" in p["phase_detail"]
    assert p["tickets"][0]["status"] == "ready"  # the bug waits for the next round, it is not FAILED
    assert sprints._verify_fix(project, threading.Event(), "S1", "Sprint S1") is True  # "continue": 2 more rounds
    s = store.load(project)["plan"]["sprints"][1]
    assert (s["status"], s["rounds"]) == ("done", 4) and len(calls) == 4 and len(fixes) == 2


def test_run_stops_at_a_failing_sprint(project, monkeypatch):
    seen = []
    monkeypatch.setattr(sprints, "_run_sprint", lambda pid, ev, sid: seen.append(sid) or sid != "S1")
    assert sprints.run(project, threading.Event()) is False and seen == ["S0", "S1"]
    assert not store.load(project).get("built")


def test_skip_sprint_carries_it_over(project, monkeypatch):
    p = store.load(project)
    p["plan"]["sprints"][1]["status"] = "active"
    store.save(p)
    actions.skip_sprint(project, "S1")
    s = store.load(project)["plan"]["sprints"][1]
    assert s["status"] == "carried" and s["carried"] == ["REQ-1", "REQ-2"]
    with pytest.raises(RuntimeError, match="not an open sprint"):
        actions.skip_sprint(project, "S1")


def test_smoke_failures_do_not_block_sprints():
    smoke = {"passed": False, "stage": "smoke", "detail": "smoke command failed (exit 22)"}
    out = verify.smoke_not_blocking(smoke)
    assert out["passed"] is True and out["smoke_failed"] and "not blocking during sprints" in out["detail"]
    start = {"passed": False, "stage": "start", "detail": "the app exited during start-up"}
    assert verify.smoke_not_blocking(start) is start  # the app must still start and get ready


def test_reopen_a_carried_sprint(project, monkeypatch):
    from app.project import tickets
    p = store.load(project)
    p["plan"]["sprints"][0]["status"] = "carried"
    p["plan"]["sprints"][1]["status"] = "active"
    story = tickets.add(p, "S0", "skeleton", "task")
    bug = tickets.add(p, "S0", "run gate fails", "bug")
    for t in (story, bug):
        tickets.set_status(p, t["id"], "failed", "scrum-master")
    store.save(p)
    actions.reopen_sprint(project, "S0")
    p = store.load(project)
    assert [s["status"] for s in p["plan"]["sprints"]] == ["active", "todo"]
    assert [t["status"] for t in p["tickets"]] == ["qa", "ready"]
    assert p["decisions"][-1]["text"].startswith("Sprint S0 reopened")
    with pytest.raises(RuntimeError, match="not a finished sprint"):
        actions.reopen_sprint(project, "S1")


def test_a_failing_story_reopens_its_ticket_and_the_fixer_works_on_it(project, monkeypatch):
    from app.project import tickets
    p = store.load(project)
    story = tickets.add(p, "S1", "story 2", "story", requirements=["REQ-2"])
    tickets.comment(p, story["id"], "user", "mind negative numbers")
    tickets.set_status(p, story["id"], "qa", "scrum-master")
    store.save(p)
    heads, refs = [], []

    def fix(pid, ev, n, failing, blocked, gates, stalled, on_item=None):
        for item in fixing.fix_items(store.load(pid), failing, blocked, gates, stalled):
            heads.append(on_item(item, "start"))
            refs.append(item.get("ref"))
            assert tickets.get(store.load(pid), story["id"])["status"] == "in_progress"
            on_item(item, "done", {"report": {"summary": f"fixed {item['key']}"}})

    scripted_verify(monkeypatch, [["REQ-2"], []])
    monkeypatch.setattr(fixing, "fix_iteration", fix)
    sprints._verify_fix(project, threading.Event(), "S1", "Sprint S1")
    t = store.load(project)["tickets"]
    assert len(t) == 1 and t[0]["status"] == "done" and t[0]["reopens"] == 1  # no bug ticket
    user, finding, report = t[0]["comments"]
    assert user["text"] == "mind negative numbers"
    assert finding["by"] == "qa" and "Requirement REQ-2 FAILS verification" in finding["text"]
    assert report["text"] == "Report: fixed REQ-2" and refs == [("ticket", story["id"])]
    assert heads[0].startswith(f"TICKET {story['id']} (story): story 2\nStart by reading the ticket with read_task")
    assert "mind negative numbers" not in heads[0]  # the fixer reads the thread with read_comments
    assert [h["status"] for h in t[0]["history"]][-5:] == ["reopened", "assigned", "in_progress", "qa", "done"]


def test_workers_use_the_task_tools_on_their_ticket(project):
    from app.project import tickets
    p = store.load(project)
    t = tickets.add(p, "S1", "a")
    store.save(p)
    tb, _ = builder_agent.toolbox(project, "builder:TKT-1", ("ticket", t["id"]))
    assert {"read_task", "read_comments", "write_comment"} <= set(tb.names)
    out, _ = tb.execute("write_comment", {"text": "used Decimal as asked"})
    assert out == "comment 1 added to TKT-1"
    assert tb.execute("read_comments", {})[0].endswith("[1] builder:TKT-1: used Decimal as asked")
    assert tb.execute("read_task", {})[0].startswith("TICKET TKT-1 (task): a")
    tb, _ = builder_agent.toolbox(project, "fixer:REQ-1", ("story", "REQ-1"))
    assert not {"read_task", "read_comments", "write_comment"} & set(tb.names)


def test_a_ticket_given_to_the_worker_is_built_on_its_own_branch(project, monkeypatch):
    from app.project import tickets
    seen = []

    def builder(pid, stop_ev, role, instruction, focus=None, squash=None, ref=None):
        (store.workspace(pid) / "x.txt").write_text("x")
        seen.append((role, ref, branches.current_branch(store.workspace(pid)), "keep it small" in instruction))
        store.git_commit(pid, role)
        return {"ok": True, "result": "built", "report": {"summary": "built x"}}

    monkeypatch.setattr(build, "run_builder", builder)
    p = store.load(project)
    t = tickets.add(p, "S1", "x", requirements=["REQ-1"])
    tickets.comment(p, t["id"], "user", "keep it small")
    tickets.hand_over(p, t["id"], "worker-1")
    p["status"] = "stopped"
    store.save(p)
    pipeline.to_development(project)
    sprints.work_on(project, threading.Event(), t["id"])
    p = store.load(project)
    assert seen == [("builder:TKT-1", ("ticket", "TKT-1"), "ticket-tkt-1", False)]  # comments: read_comments
    t = p["tickets"][0]
    assert t["status"] == "review" and t["comments"][-1]["text"] == "Report: built x"
    assert p["status"] == "stopped"  # the project keeps its status
    ws = store.workspace(project)
    assert branches.current_branch(ws) == "development" and (ws / "x.txt").exists()
