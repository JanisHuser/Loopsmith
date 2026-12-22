import json
import pytest

from app.agents import base, builder, devops
from app.core import store
from app.project import ticket_failures, tickets

RUN = {"start": "uvicorn app.main:app --port 8000", "ready": "curl -sf http://localhost:8000/health",
       "smoke": "curl -sf http://localhost:8000/api/projects"}


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("api", "an api")
    p["plan"] = {"stack": "py", "contract": "c", "run": dict(RUN)}
    store.save(p)
    return p["id"]


def hook(pid):
    return builder.run_commands_hook(pid, "builder:TKT-2", lambda: "run: PASS")


def test_a_worker_corrects_a_wrong_ready_probe(project):
    out = hook(project)("the app has no /health", ready="curl -s -o /dev/null http://localhost:8000/")
    assert out.startswith("run commands changed (ready: `curl -sf http://localhost:8000/health` -> `curl -s")
    assert out.endswith("run: PASS")
    run = store.load(project)["plan"]["run"]
    assert run == {**RUN, "ready": "curl -s -o /dev/null http://localhost:8000/"}
    assert "builder:TKT-2 changed the run commands" in store.read_events(project, 0)[0][-1]["text"]


@pytest.mark.parametrize("args, error", [
    ({"smoke": ""}, "cannot be removed"),
    ({"ready": "true"}, "checks nothing"),
    ({"smoke": "echo ok"}, "checks nothing"),
    ({"start": "exit 0"}, "checks nothing"),
    ({}, "give the command"),
])
def test_the_run_gate_cannot_be_switched_off(project, args, error):
    assert error in hook(project)("because", **args)
    assert store.load(project)["plan"]["run"] == RUN


def test_a_reason_is_required(project):
    assert hook(project)(" ", ready="curl -sf http://localhost:8000/").startswith("error: say why")


def test_the_tool_comes_with_its_skill(project):
    tb = builder.Builder(project).toolbox
    assert "set_run_commands" not in tb.names and tb.names[-1] == "finish"
    tb.execute("use_skill", {"name": "run-commands"})
    assert "set_run_commands" in tb.names and tb.names[-1] == "finish"


def test_the_run_app_tool_runs_the_app_where_and_how_the_run_gate_does(project, monkeypatch):
    from app.workspace import phases, sandbox
    store.mutate(project, lambda p: p["plan"].update(setup_command="pip install uvicorn"))
    seen = {}

    def fake_run_app(ws, run, ready_timeout, smoke_timeout, setup=""):
        seen.update(profile=sandbox._profile.get(), setup=setup, run=run)
        return {"skipped": False, "passed": True, "detail": "started, ready, smoke passed", "output": "ok"}
    monkeypatch.setattr(phases, "run_app", fake_run_app)
    assert builder.phase_tool_hooks(project)["run_app"]().startswith("run: PASS")
    assert seen == {"profile": "prod", "setup": "pip install uvicorn", "run": RUN}


@pytest.fixture
def ticket(project, monkeypatch):
    monkeypatch.setattr(store, "emit", lambda *a, **k: None)
    p = store.load(project)
    p["requirements"] = [{"id": "REQ-1", "title": "r"}]
    t = tickets.add(p, "F1", "vendors", "story", requirements=["REQ-1"])
    tickets.add(p, "F1", "uses vendors", depends_on=[t["id"]])
    store.save(p)
    return project, t["id"]


def box(ticket, **kw):
    pid, tid = ticket
    return builder.Builder(pid, f"builder:{tid}", ref=("ticket", tid), **kw).toolbox


def test_a_worker_is_offered_only_skills_whose_tools_it_may_use(ticket, monkeypatch):
    monkeypatch.setattr(devops, "on", lambda: False)
    assert set(box(ticket).offered) == {"debugging", "mocks", "split-ticket", "run-commands", "quality"}
    monkeypatch.setattr(devops, "on", lambda: True)
    assert {"environment", "disputed-check"} <= set(box(ticket, dispute=lambda r, w: "").offered)
    assert "split-ticket" not in builder.Builder(ticket[0]).toolbox.offered  # no ticket to split


def test_rewriting_existing_code_is_posted_to_the_ticket_for_qa(ticket):
    pid, tid = ticket
    ws = store.workspace(pid)
    (ws / "tests").mkdir()
    (ws / "tests/test_v.py").write_text("def test_x():\n    pass\n")
    box(ticket).execute("allow_rewrite", {"paths": "tests/test_v.py", "reason": "a duplicate of test_vendor.py"})
    note = tickets.get(store.load(pid), tid)["comments"][-1]
    assert "tests/test_v.py (a unit test)" in note["text"] and "a duplicate of test_vendor.py" in note["text"]


def test_a_dispute_is_answered_in_the_run_and_at_most_twice(ticket):
    asked = []
    tb = box(ticket, dispute=lambda rid, why: asked.append((rid, why)) or "UPHELD: no")
    for _ in range(2):
        assert tb.execute("dispute_check", {"req_id": "req-1", "reason": "set -e"})[0] == "UPHELD: no"
    out = tb.execute("dispute_check", {"req_id": "REQ-1", "reason": "again"})[0]
    assert out.startswith("error:") and "ask_clarification" in out and asked == [("REQ-1", "set -e")] * 2


def test_only_a_failing_locked_check_can_be_disputed(ticket):
    """TKT-111 disputed REQ-1 over tests/test_structure.py, an unlocked unit test: a verifier run rewrote nothing."""
    asked = []
    gate = (False, "REQ-2 check: FAIL (exit 1) (`bash .loopsmith/acceptance/req_2.sh`)\n"
                   "REQ-1 check: PASS (`bash .loopsmith/acceptance/req_1.sh`)\ntests: FAIL (`pytest` exit 1)")
    tb = box(ticket, dispute=lambda rid, why: asked.append(rid) or "UPHELD: no", run_checks=lambda: gate)
    first = tb.execute("dispute_check", {"req_id": "REQ-1", "reason": "docs/ is in no requirement"})[0]
    assert first.startswith("error: call run_checks first") and asked == []
    tb.execute("run_checks", {})
    out = tb.execute("dispute_check", {"req_id": "REQ-1", "reason": "docs/ is in no requirement"})[0]
    assert out.startswith("error: REQ-1's locked check is not failing") and "REQ-2 check: FAIL" in out
    assert "edit_file" in out and asked == []
    assert tb.execute("dispute_check", {"req_id": "REQ-2", "reason": "set -e"})[0] == "UPHELD: no"
    assert asked == ["REQ-2"]


def test_a_package_installed_by_hand_and_declared_nowhere_refuses_the_finish(ticket):
    """TKT-15: httpx installed by hand passed its finish gate and QA, then failed on the feature branch."""
    pid, _tid = ticket
    ws = store.workspace(pid)
    (ws / "requirements.txt").write_text("fastapi==0.115.0\npsycopg2-binary==2.9.9\n")
    tb = box(ticket, finish_gate=lambda: (True, "tests: PASS"))
    tb.hand_installed = ["httpx", "psycopg2_binary"]
    out = tb.execute("finish", {"summary": "done"})[0]
    assert "dependencies: FAIL" in out and "httpx" in out and "psycopg2" not in out.split("FAIL", 1)[1]
    assert ticket_failures.failure_keys(out) == ["gate:dependencies"]
    (ws / "requirements.txt").write_text("fastapi==0.115.0\npsycopg2-binary==2.9.9\nhttpx>=0.27\n")
    assert tb.execute("finish", {"summary": "done"})[0] == "done"


def test_a_ticket_nobody_worked_on_yet_cannot_be_split(ticket):
    """The recipe manager's TKT-21: an 8B leaf split it 20 s after reading it, before it had written a line."""
    pid, tid = ticket
    tb = box(ticket)
    out = tb.execute("split_ticket", {"keep": "models exist", "rest": "API: add the routes"})[0]
    assert out.startswith("error: too early to split") and "write_file" in out and "run_tests" in out
    assert not tickets.get(store.load(pid), tid).get("split")
    store.mutate(pid, lambda p: tickets.get(p, tid).update(attempts=1))  # an earlier run worked on it
    assert "follow-up tickets" in tb.execute("split_ticket", {"keep": "models exist", "rest": "API: add the routes"})[0]


def test_a_run_on_the_leaf_model_cannot_split_its_ticket(ticket):
    pid, tid = ticket
    store.mutate(pid, lambda p: tickets.get(p, tid).update(attempts=1))
    tb = builder.Builder(pid, f"leaf:{tid}", ref=("ticket", tid)).toolbox
    tb.changes = 1
    out = tb.execute("split_ticket", {"keep": "models exist", "rest": "API: add the routes"})[0]
    assert out.startswith("error: this run cannot split") and "edit_file" in out and "call finish" in out
    assert not tickets.get(store.load(pid), tid).get("split")


def test_a_worker_splits_its_ticket(ticket):
    tb = box(ticket)
    tb.changes = 1  # it wrote a file in this run
    out = tb.execute("split_ticket", {"keep": "models exist", "rest": "API: add the routes\nUI: add the page"})[0]
    assert "TKT-3, TKT-4" in out
    again = tb.execute("split_ticket", {"keep": "a", "rest": "b"})[0]
    assert again.startswith("error: TKT-1 was split already")


@pytest.mark.parametrize("failure", [
    "E           TypeError: object of type 'Mock' has no len()",
    "E               AttributeError: Mock object has no attribute 'save'",
    "E           AssertionError: Expected 'error' to have been called.",
    "E        +  where False = <MagicMock name='logger.error' id='126907679868640'>.called",
    "E           AssertionError: info('Searching recipes with query: test') call not found",
])
def test_a_test_that_fails_on_its_mock_brings_the_skill_on_mocks_once(ticket, failure):
    """Four of the 30B's five latest runs that ended at the step limit were on a mock set up wrong."""
    tb = box(ticket)
    tb.hooks["run_tests"] = lambda target="": f"tests: FAIL (`pytest` exit 1)\n{failure}"
    first, again = (tb.execute("run_tests", {})[0] for _ in range(2))
    assert first.startswith("tests: FAIL") and "=== SKILL: mocks ===" in first
    assert "Patch the name where the code under test looks it up" in first
    assert "SKILL: mocks" not in again and again == f"tests: FAIL (`pytest` exit 1)\n{failure}"


def test_a_failure_that_is_not_about_a_mock_brings_nothing(ticket):
    tb = box(ticket)
    tb.hooks["run_tests"] = lambda target="": "tests: FAIL (`pytest` exit 1)\nE       assert 500 == 200"
    assert tb.execute("run_tests", {})[0] == "tests: FAIL (`pytest` exit 1)\nE       assert 500 == 200"
    tb.execute("write_file", {"path": "notes.md", "content": "a <Mock name='x' id='1'> in a text"})
    assert "mocks" not in tb.loaded  # only a test's result, never a file's text


def test_a_repeated_refusal_brings_the_debugging_skill(ticket):
    answers = iter([(False, "REQ-1 check: FAIL"), (False, "REQ-2 check: FAIL"), (False, "REQ-2 check: FAIL"),
                    (False, "REQ-2 check: FAIL"), (True, "ok")])
    tb = box(ticket, finish_gate=lambda: next(answers))
    outs = [tb.execute("finish", {"summary": "s"})[0] for _ in range(5)]
    assert ["SKILL: debugging" in o for o in outs] == [False, False, True, False, False]
    assert "same failure as last time (REQ-2)" in outs[2] and outs[4] == "s"


@pytest.mark.parametrize("change, role, skills", [
    ({}, "builder:TKT-1", []),
    ({"reopens": 2}, "builder:TKT-1", ["debugging"]),
    ({"key": "gate:run"}, "builder:TKT-1", ["run-commands"]),
    ({"comments": [{"kind": "diagnosis", "text": "Diagnosis (too_big): x"}]}, "builder:TKT-1", ["split-ticket"]),
    ({}, "fixer:quality", ["quality"])])
def test_the_skills_a_worker_starts_with(ticket, change, role, skills):
    pid, tid = ticket
    p = store.load(pid)
    tickets.get(p, tid).update(change)
    assert builder.start_skills(p, role, ("ticket", tid)) == ["implement", *skills]


def test_a_worker_is_the_base_agent_with_skills(ticket, monkeypatch):
    pid, tid = ticket
    def change(p):
        tickets.get(p, tid)["key"] = "gate:run"
        p["plan"].update(setup_command="true")
    store.mutate(pid, change)
    seen = {}

    def agent(pid, role, system, task, tb, **kw):
        seen.update(system=system, names=list(tb.names), task=task)
        return {"ok": True, "result": "done"}
    monkeypatch.setattr(base, "run_agent", agent)
    builder.Builder(pid, f"builder:{tid}", "do it", ref=("ticket", tid)).build()
    assert seen["system"].startswith(base.BASE) and "senior software engineer" in seen["system"]
    start, more = seen["system"].split("MORE SKILLS.")
    assert "SKILL: run-commands" in start and "- run-commands:" not in more and "- debugging:" in more
    assert "set_run_commands" in seen["names"]  # it starts with the tools of the skills it starts with
    assert len(seen["system"]) < 6500 and "YOUR TASK" in seen["task"]  # the base stays small


def test_the_tools_of_a_worker_stay_small(ticket):
    """They are sent with every step, and local models often have a small context: say it shorter, or move it to the
    skill that brings the tool, before raising this. Raised once, from 5600, for replace_lines: said shorter first, as
    two optional fields of edit_file, the 8B sent 9 of 14 edits of a run with neither `old` nor the line numbers."""
    tb = box(ticket, dispute=lambda r, w: "")
    assert len(json.dumps(tb.schemas)) < 6000


def test_a_worker_whose_finish_is_refused_too_often_gets_debugging_first_then_its_run_ends(ticket):
    tb = box(ticket, finish_gate=lambda: (False, "REQ-1 check: FAIL"))
    outs = [tb.execute("finish", {"summary": "s"})[0] for _ in range(3)]
    assert tb.max_refusals == 3 and "WARNING" not in outs[0]
    assert "SKILL: debugging" in outs[1] and "WARNING: your next refused finish" in outs[1]
    assert tb.ended.startswith("finish refused 3 times in this run")


def test_the_builder_is_told_it_may_update_a_unit_test_its_ticket_deliberately_changes(ticket):
    # workers kept calling finish while a "not implemented" unit test failed, believing all tests were locked
    text = builder.Builder(ticket[0]).system()
    assert "Unit tests (outside `.loopsmith/`) are not locked" in text and "update it to the new behaviour" in text
    assert "Never weaken, skip or remove a test" in text


def test_a_worker_corrects_the_setup_command_and_it_is_tried_first(project):
    out = hook(project)("no such package", setup="echo not found; exit 1")
    assert out.startswith("error: the new setup command fails too") and "not found" in out
    assert not store.load(project)["plan"].get("setup_command")
    out = hook(project)("sqlite3 is part of python", setup="true")
    assert out.startswith("run commands changed (setup: `` -> `true`)") and out.endswith("run: PASS")
    assert store.load(project)["plan"]["setup_command"] == "true"


def test_the_start_command_cannot_become_an_install(project):
    out = hook(project)("setup is broken", start="cd /workspace && pip install fastapi")
    assert "Packages belong in `setup`" in out and store.load(project)["plan"]["run"] == RUN


def test_a_test_command_is_only_replaced_when_it_runs_no_tests(project):
    store.mutate(project, lambda p: p["plan"].update(test={"command": "exit 1"}))
    assert "the test command works" in hook(project)("they fail", test="exit 0 # fewer")
    store.mutate(project, lambda p: p["plan"].update(test={"command": "no-such-runner"}))
    assert "was not saved" in hook(project)("typo", test="no-such-runner-either")
    assert hook(project)("typo", test="exit 1 # the suite").startswith("run commands changed (test:")


def test_a_failed_setup_names_the_way_out():
    assert "set_run_commands(setup=...)" in builder.setup_hint({"stage": "setup", "passed": False})
    assert builder.setup_hint({"stage": "start", "passed": False}) == builder.setup_hint({"skipped": True}) == ""


def test_a_worker_runs_its_finish_checks_without_a_refused_finish(ticket):
    answers = iter([(False, "REQ-1 check: FAIL (exit 1)"), (True, "REQ-1 check: PASS")])
    tb = box(ticket, finish_gate=lambda: (False, "x"), run_checks=lambda: next(answers), checks="- REQ-1 check: `c`")
    assert "run_checks" in tb.names and tb.names[-1] == "finish"
    out = tb.execute("run_checks", {})[0]
    assert "would refuse your finish" in out and "did not count" in out and tb.refusals == 0
    assert tb.execute("run_checks", {})[0].endswith("All of it passes: call finish.")
    assert "run_checks" not in box(ticket).names  # no gate, nothing to run


def test_the_worker_is_told_what_its_finish_checks(ticket):
    pid, tid = ticket
    store.mutate(pid, lambda p: p["plan"].update(setup_command=""))
    w = builder.Builder(pid, f"builder:{tid}", "do it", ref=("ticket", tid), checks="- REQ-1 check: `bash r.sh`")
    task = w.task()
    assert "WHAT YOUR FINISH CHECKS" in task and "- REQ-1 check: `bash r.sh`" in task
    assert task.index("WHAT YOUR FINISH CHECKS") < task.index("YOUR TASK ===")
    assert "WHAT YOUR FINISH CHECKS" not in builder.Builder(pid, f"builder:{tid}", "do it", ref=("ticket", tid)).task()


REGRESSED = f"REQ-1 check: FAIL (exit 1) (`c`) {builder.REGRESSION}\nREQ-2 check: PASS"


def test_a_regression_that_fails_twice_is_settled_not_edited_around(ticket):
    # TKT-60: REQ-6 asked for a login, REQ-1's check calls the API without one: 970 calls of editing back and forth
    tb = box(ticket, finish_gate=lambda: (False, REGRESSED), dispute=lambda r, w: "UPHELD")
    first, second = (tb.execute("finish", {"summary": "s"})[0] for _ in range(2))
    assert "contradiction" not in first
    assert "REQ-1 passed before this ticket and fails again" in second and "undo_changes" in second
    assert "dispute_check" in second and "SKILL: disputed-check" in second
    assert "SKILL: debugging" not in second  # not one more round of debugging the same thing


def test_a_contradiction_goes_to_the_user_when_no_dispute_is_left(ticket):
    tb = box(ticket, run_checks=lambda: (False, REGRESSED), finish_gate=lambda: (False, REGRESSED))
    tb.execute("run_checks", {})
    out = tb.execute("finish", {"summary": "s"})[0]  # run_checks and finish see the same regression
    assert "fails again" in out and "ask_clarification" in out and "dispute_check" not in out


@pytest.fixture
def leaf(ticket):
    """TKT-1 as a spec'd leaf: it changes calc.py and writes tests/test_calc.py::test_add first."""
    pid, tid = ticket
    ws = store.workspace(pid)
    (ws / "calc.py").write_text("def add(a, b):\n    return 0\n")
    p = store.load(pid)
    p["requirements"] = [{"id": "REQ-1", "title": "adds", "acceptance_criteria": ["add 2 3 prints 5"]},
                         {"id": "REQ-2", "title": "subtracts", "acceptance_criteria": ["sub 7 2 prints 5"]}]
    p["plan"].update(setup_command="", contract="FULL CONTRACT: every module of the app")
    tickets.get(p, tid).update(criteria=["REQ-1.1"], files=["calc.py", "util.py"], interface="def add(a, b) -> int",
                               done_when=["tests/test_calc.py::test_add"])
    store.save(p)
    return pid, tid


def worker(leaf):
    pid, tid = leaf
    return builder.Builder(pid, f"builder:{tid}", "do it", ref=("ticket", tid))


def test_a_leaf_starts_with_its_bundle_and_its_part_of_the_contract(leaf):
    task = worker(leaf).task()
    assert "=== YOUR LEAF: TKT-1 ===" in task and "- REQ-1.1 (REQ-1: adds): add 2 3 prints 5" in task
    assert "    2|     return 0" in task and "--- util.py (new file)" in task
    assert "- REQ-2: subtracts" in task and "sub 7 2 prints 5" not in task
    assert "CONTRACT:\ndef add(a, b) -> int" in task and "FULL CONTRACT" not in task and "CONTRACT.md" in task
    assert task.index("YOUR LEAF") < task.index("YOUR TASK ===")


def test_a_ticket_without_files_keeps_the_full_context(ticket):
    pid, tid = ticket
    store.mutate(pid, lambda p: p["plan"].update(setup_command=""))
    w = builder.Builder(pid, f"builder:{tid}", "do it", ref=("ticket", tid))
    task = w.task()
    assert "YOUR LEAF" not in task and "CONTRACT:\nc\n" in task and "REQUIREMENTS FOR THIS TASK" not in task
    assert w.max_steps is None and w.toolbox.known == {}


def test_a_leaf_has_its_own_step_budget(leaf):
    from app.agents import context
    assert worker(leaf).max_steps == context.LEAF_STEPS == 40
    assert builder.Builder.max_steps is None  # the others keep the configured limit


def test_reading_a_file_of_the_bundle_says_it_is_in_the_context_once(leaf):
    w = worker(leaf)
    w.task()
    tb = w.toolbox
    first = tb.execute("read_file", {"path": "calc.py"})[0]
    assert first == "already in your context (TKT-1 bundle): calc.py — read it again only after you changed it"
    assert "    2|     return 0" in tb.execute("read_file", {"path": "calc.py"})[0]  # asked again: the content


def test_a_file_changed_since_the_bundle_is_read_normally(leaf):
    w = worker(leaf)
    w.task()
    tb = w.toolbox
    tb.execute("edit_file", {"path": "calc.py", "old": "return 0", "new": "return a + b"})
    assert "    2|     return a + b" in tb.execute("read_file", {"path": "calc.py"})[0]


def test_a_refusal_that_names_the_contradiction_is_told_apart():
    from app.agents import builder as b
    assert b.is_contradiction("error: finish refused\nREQ-1 check: FAIL"
                              + b.CONTRADICTION.format(reqs="REQ-1", how=b.ASK))
    assert not b.is_contradiction("error: finish refused\nREQ-1 check: FAIL") and not b.is_contradiction("")


def test_a_404_where_the_ready_check_probes_is_named_with_both_ways_out():
    log = ('INFO:     Uvicorn running on http://0.0.0.0:8000\n'
           'INFO:     127.0.0.1:57598 - "GET /health HTTP/1.1" 404 Not Found\n')
    run = {"passed": False, "stage": "ready", "log": log,
           "detail": "not ready within 60s (`curl -sf http://localhost:8000/health`)"}
    hint = builder.setup_hint(run)
    assert "answers 404 on /health" in hint and "set_run_commands" in hint
    assert builder.setup_hint({**run, "log": log.replace("404 Not Found", "500 Internal Server Error")}) == ""
    assert builder.setup_hint({**run, "passed": True}) == ""
    assert builder.setup_hint({**run, "stage": "setup"}) == builder.SETUP_FAILED


def test_run_app_tells_a_ticket_that_its_own_playbook_change_broke_the_sandbox(ticket, monkeypatch):
    """TKT-11's leaf kept rewriting base.yml after run_app; the feature branch's version worked."""
    import contextlib
    pid, tid = ticket
    ws = store.workspace(pid)
    (ws / "ansible").mkdir()
    (ws / "ansible" / "base.yml").write_text("- hosts: localhost\n")
    store.git_commit(pid, "TKT-9: before")
    (ws / "ansible" / "base.yml").write_text("- hosts: localhost\n  tasks: [{apt: {name: python3.12}}]\n")
    store.git_commit(pid, f"{tid}: an earlier run")
    monkeypatch.setattr(builder.sandbox, "fresh_prod", lambda *a, **k: contextlib.nullcontext())
    monkeypatch.setattr(builder.phases, "run_app", lambda *a, **k: {
        "skipped": False, "passed": False, "stage": "start", "output": "", "log": "",
        "detail": "the app exited during start-up (exit 3); this sandbox's playbooks failed when it was created"})
    out = builder.phase_tool_hooks(pid, tid)["run_app"]()
    assert "this ticket changed them: ansible/base.yml" in out and "undo_changes" in out
    assert out.startswith("FIRST: The sandbox's playbooks failed")  # above the playbooks' output, where it is read
    assert "changed them" not in builder.phase_tool_hooks(pid)["run_app"]()  # no ticket: nothing to name


def test_a_run_on_the_leaf_model_is_not_offered_the_split(ticket):
    """81 split_ticket calls of the recipe manager's leaf runs, 70 of them refused: a tool that is always refused
    is not in the list, and asking for it says what the run does instead."""
    pid, tid = ticket
    leaf_run = builder.Builder(pid, f"leaf:{tid}", ref=("ticket", tid))
    assert "split_ticket" not in leaf_run.grants() and "split-ticket" not in leaf_run.toolbox.offered
    out = leaf_run.toolbox.execute("use_skill", {"name": "split-ticket"})[0]
    assert out.startswith("error: this run cannot split") and "call finish" in out
    assert "split_ticket" in builder.Builder(pid, f"builder:{tid}", ref=("ticket", tid)).grants()


def test_a_run_on_the_leaf_model_does_not_change_the_environment(ticket, monkeypatch):
    """13 of the recipe manager's 71 runs on the 8B answered a failing test by rewriting requirements.txt, up to 34
    times in one run, with packages that do not exist (jose==1.0.0, fastapi==0.21.0): then the install failed too."""
    monkeypatch.setattr(devops, "on", lambda: True)
    pid, tid = ticket
    ws = store.workspace(pid)
    (ws / "requirements.txt").write_text("fastapi==0.115.0\n")
    leaf_run = builder.Builder(pid, f"leaf:{tid}", ref=("ticket", tid))
    tb = leaf_run.toolbox
    assert "write_playbook" not in leaf_run.grants() and "environment" not in tb.offered
    edit = {"path": "requirements.txt", "old": "fastapi==0.115.0", "new": "fastapi==0.115.0\njose==1.0.0"}
    for out in (tb.execute("edit_file", edit)[0],
                tb.execute("write_file", {"path": "requirements.txt", "content": "jose==1.0.0\n"})[0],
                tb.execute("edit_file", {"path": "requirements.txt", "start_line": 1, "end_line": 1, "new": "x"})[0],
                tb.execute("write_file", {"path": "pyproject.toml", "content": "[project]\n"})[0],
                tb.execute("write_file", {"path": "ansible/dev.yml", "content": "- hosts: all\n"})[0]):
        # the refusal says what the run does instead: nothing here is a dead end
        assert out.startswith("error: not for this run:") and "write_comment, then call finish" in out
        assert "your ticket's own files" in out and "The next run on this ticket installs it" in out
    assert (ws / "requirements.txt").read_text() == "fastapi==0.115.0\n" and not (ws / "pyproject.toml").exists()
    assert tb.changes == 0
    for out in (tb.execute("use_skill", {"name": "environment"})[0],
                tb.execute("write_playbook", {"kind": "dev", "content": "- hosts: all\n"})[0]):
        assert out.startswith("error: not for this run: the environment is the project's packages and sandboxes")
    # its own files are its to write, as before
    assert tb.execute("write_file", {"path": "calc.py", "content": "x = 1\n"})[0].startswith("wrote calc.py")


def test_a_run_on_the_builder_model_changes_the_environment_as_before(ticket, monkeypatch):
    monkeypatch.setattr(devops, "on", lambda: True)
    pid, tid = ticket
    (store.workspace(pid) / "requirements.txt").write_text("fastapi==0.115.0\n")
    run = builder.Builder(pid, f"builder:{tid}", ref=("ticket", tid))
    assert "write_playbook" in run.grants() and "environment" in run.toolbox.offered and not run.toolbox.locked
    edit = {"path": "requirements.txt", "old": "fastapi==0.115.0", "new": "fastapi==0.115.0\nhttpx==0.28.0"}
    assert run.toolbox.execute("edit_file", edit)[0] == "edited requirements.txt"


def test_a_leafs_task_says_where_its_tests_stand_and_goes_on_without_when_that_cannot_be_run(leaf, monkeypatch):
    pid, tid = leaf
    stands = "=== WHERE YOUR TESTS STAND ===\ndone_when tests/test_calc.py::test_add: FAIL (missing)"
    task = builder.Builder(pid, f"leaf:{tid}", "do it", ref=("ticket", tid), standing=lambda: stands).task()
    assert stands in task and task.index("ITS FILES") < task.index(stands) < task.index("=== YOUR TASK ===")
    assert "WHERE YOUR TESTS STAND" not in builder.Builder(pid, f"leaf:{tid}", "do it", ref=("ticket", tid)).task()
    said = []
    monkeypatch.setattr(store, "emit", lambda pid, kind, text, **k: said.append((kind, text)))

    def broken():
        raise RuntimeError("no sandbox")
    task = builder.Builder(pid, f"leaf:{tid}", "do it", ref=("ticket", tid), standing=broken).task()
    assert "WHERE YOUR TESTS STAND" not in task and "=== YOUR TASK ===\ndo it" in task
    assert said and said[0][0] == "warn" and "no sandbox" in said[0][1]
    empty = builder.Builder(pid, f"leaf:{tid}", "do it", ref=("ticket", tid), standing=lambda: "").task()
    assert "\n\n\n\n=== YOUR TASK" not in empty


def test_an_acceptance_check_typed_into_the_shell_reaches_the_gates_run_of_it(ticket, monkeypatch):
    """run_command asks the hook the loop gave the builder (finish_gate.by_hand), not the ticket's own gate."""
    pid, tid = ticket
    tb = builder.Builder(pid, f"builder:{tid}", ref=("ticket", tid), run_checks=lambda: (True, "tests: PASS"),
                         by_hand=lambda cmd: f"REQ-2 check: FAIL for {cmd.split()[-1]}").toolbox
    out = tb.execute("run_command", {"command": "pytest .loopsmith/acceptance/test_req_2.py"})[0]
    assert out.endswith("REQ-2 check: FAIL for .loopsmith/acceptance/test_req_2.py") and "tests: PASS" not in out


def test_a_leaf_models_run_is_given_its_leafs_own_files_for_rewrites(leaf, ticket):
    """Only a leaf model's run on a specified leaf: the builder model on the same ticket, and a ticket that names no
    files, may still say why existing code has to go."""
    pid, tid = leaf
    assert builder.Builder(pid, f"leaf:{tid}", ref=("ticket", tid)).toolbox.own == {
        "calc.py", "util.py", "tests/test_calc.py"}
    assert builder.Builder(pid, f"builder:{tid}", ref=("ticket", tid)).toolbox.own is None
    store.mutate(pid, lambda p: tickets.get(p, tid).update(files=[]))
    assert builder.Builder(pid, f"leaf:{tid}", ref=("ticket", tid)).toolbox.own is None


def test_every_run_on_a_specified_leaf_knows_where_its_own_tests_are(leaf, ticket):
    """Whatever model it runs on: the recipe manager's TKT-66 lost its test file to a run on the builder model."""
    pid, tid = leaf
    for role in (f"leaf:{tid}", f"builder:{tid}"):
        assert builder.Builder(pid, role, ref=("ticket", tid)).toolbox.done_by == {
            "tests/test_calc.py": ["tests/test_calc.py::test_add"]}, role
    store.mutate(pid, lambda p: tickets.get(p, tid).update(files=[]))
    assert builder.Builder(pid, f"builder:{tid}", ref=("ticket", tid)).toolbox.done_by == {}
    assert builder.Builder(pid, "builder").toolbox.done_by == {}  # no ticket


def test_a_run_on_the_leaf_model_is_not_given_the_projects_quality_checks(ticket):
    """162 of the recipe manager's 176 run_quality calls were a leaf model's: one run called it 13 times in three
    minutes, each time answered with the whole project's findings, and changed nothing of its ticket."""
    pid, tid = ticket
    leaf_run = builder.Builder(pid, f"leaf:{tid}", ref=("ticket", tid))
    tb = leaf_run.toolbox
    assert "run_quality" not in leaf_run.grants() and "quality" not in tb.offered
    for out in (tb.execute("run_quality", {})[0], tb.execute("use_skill", {"name": "quality"})[0]):
        assert out.startswith("error: not for this run: the quality and structure checks")
        assert "run_tests" in out and "call finish" in out  # the way on, in the same run
    other = builder.Builder(pid, f"builder:{tid}", ref=("ticket", tid))
    assert "run_quality" in other.grants() and "quality" in other.toolbox.offered


def test_in_a_designed_project_a_worker_keeps_the_design_disputes_a_stub_and_does_not_split(ticket):
    pid, tid = ticket
    stub = {"file": "m.py", "state": "filled", "signature": "def a(x: int) -> int"}
    store.mutate(pid, lambda p: p.update(stub_plan={"stubs": {"m.py:a": stub}}))
    asked = []
    design = {"dispute_signature": lambda stub, why: asked.append((stub, why)) or "kept: it is right",
              "dispute_test": lambda stub, why: "kept"}
    worker = builder.Builder(pid, f"builder:{tid}", "do it", ref=("ticket", tid), design=design)
    tb = worker.toolbox
    assert "split-ticket" not in tb.offered and "designed-code" in tb.offered
    assert worker.first_skills()[:2] == ["implement", "designed-code"]
    assert "THE DESIGN" in worker.designed() and "# m.py:a (filled)\ndef a(x: int) -> int" in worker.designed()
    assert tb.execute("dispute_signature", {"reason": "why"})[0].startswith("error: name the stub")
    for _ in range(builder.DISPUTES):
        assert tb.execute("dispute_signature", {"stub": "m.py:a", "reason": "why"})[0] == "kept: it is right"
    again = tb.execute("dispute_signature", {"stub": "m.py:a", "reason": "why"})[0]
    assert again.startswith("error: m.py:a was reviewed")
    assert asked == [("m.py:a", "why")] * builder.DISPUTES
    assert builder.Builder(pid, f"builder:{tid}", "do it", ref=("ticket", tid)).designed() == ""
