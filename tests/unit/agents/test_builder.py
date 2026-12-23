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
    smoke = {"skipped": False, "passed": False, "stage": "smoke", "detail": "smoke command failed (exit 1)",
             "output": "NotImplementedError: not implemented yet (F1)", "log": ""}
    monkeypatch.setattr(phases, "run_app", lambda *a, **kw: dict(smoke))
    out = builder.phase_tool_hooks(project)["run_app"]()  # as the gates count it: no failure of the ticket
    assert out.startswith("run: PASS: smoke command failed (exit 1) (not blocking during features")
    assert "NotImplementedError: not implemented yet (F1)" in out and "does not fail your ticket" in out
    monkeypatch.setattr(phases, "run_app", lambda *a, **kw: {**smoke, "stage": "start"})
    assert builder.phase_tool_hooks(project)["run_app"]().startswith("run: FAIL")


@pytest.fixture
def ticket(project, monkeypatch):
    monkeypatch.setattr(store, "emit", lambda *a, **k: None)
    p = store.load(project)
    p["requirements"] = [{"id": "REQ-1", "title": "r"}]
    t = tickets.add(p, "F1", "vendors", "story", requirements=["REQ-1"])
    tickets.add(p, "F1", "uses vendors")
    store.save(p)
    return project, t["id"]


def box(ticket, **kw):
    pid, tid = ticket
    return builder.Builder(pid, f"builder:{tid}", ref=("ticket", tid), **kw).toolbox


def test_a_worker_is_offered_only_skills_whose_tools_it_may_use(ticket, monkeypatch):
    monkeypatch.setattr(devops, "on", lambda: False)
    assert set(box(ticket).offered) == {"debugging", "mocks", "run-commands", "quality"}
    monkeypatch.setattr(devops, "on", lambda: True)
    assert {"environment", "disputed-check"} <= set(box(ticket, dispute=lambda r, w: "").offered)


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


@pytest.mark.parametrize("change, skills", [
    ({}, []),
    ({"reopens": 2}, ["debugging"]),
    ({"key": "gate:run"}, ["run-commands"]),
    ({"comments": [{"kind": "diagnosis", "text": "Diagnosis (plan): x"}]}, ["run-commands"])])
def test_the_skills_a_worker_starts_with(ticket, change, skills):
    pid, tid = ticket
    p = store.load(pid)
    tickets.get(p, tid).update(change)
    assert builder.start_skills(p, ("ticket", tid)) == ["implement", *skills]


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


def test_a_ticket_without_files_keeps_the_full_context(ticket):
    pid, tid = ticket
    store.mutate(pid, lambda p: p["plan"].update(setup_command=""))
    w = builder.Builder(pid, f"builder:{tid}", "do it", ref=("ticket", tid))
    task = w.task()
    assert "YOUR LEAF" not in task and "CONTRACT:\nc\n" in task and "REQUIREMENTS FOR THIS TASK" not in task
    assert w.max_steps is None and w.toolbox.known == {}


def test_a_file_changed_since_the_bundle_is_read_normally(leaf):
    w = worker(leaf)
    w.task()
    tb = w.toolbox
    tb.execute("edit_file", {"path": "calc.py", "old": "return 0", "new": "return a + b"})
    assert "    2|     return a + b" in tb.execute("read_file", {"path": "calc.py"})[0]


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
    pip = "This package has an invalid `build-system.requires` key in pyproject.toml.\nIt is not a list of strings."
    own = builder.setup_hint({**run, "stage": "setup", "log": pip})
    assert "cannot read the project's pyproject.toml" in own and "not what is wrong" in own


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


def test_a_run_on_the_builder_model_changes_the_environment_as_before(ticket, monkeypatch):
    monkeypatch.setattr(devops, "on", lambda: True)
    pid, tid = ticket
    (store.workspace(pid) / "requirements.txt").write_text("fastapi==0.115.0\n")
    run = builder.Builder(pid, f"builder:{tid}", ref=("ticket", tid))
    assert "write_playbook" in run.grants() and "environment" in run.toolbox.offered and not run.toolbox.locked
    edit = {"path": "requirements.txt", "old": "fastapi==0.115.0", "new": "fastapi==0.115.0\nhttpx==0.28.0"}
    assert run.toolbox.execute("edit_file", edit)[0] == "edited requirements.txt"


def test_an_acceptance_check_typed_into_the_shell_reaches_the_gates_run_of_it(ticket, monkeypatch):
    """run_command asks the hook the loop gave the builder (finish_gate.by_hand), not the ticket's own gate."""
    pid, tid = ticket
    tb = builder.Builder(pid, f"builder:{tid}", ref=("ticket", tid), run_checks=lambda: (True, "tests: PASS"),
                         by_hand=lambda cmd: f"REQ-2 check: FAIL for {cmd.split()[-1]}").toolbox
    out = tb.execute("run_command", {"command": "pytest .loopsmith/acceptance/test_req_2.py"})[0]
    assert out.endswith("REQ-2 check: FAIL for .loopsmith/acceptance/test_req_2.py") and "tests: PASS" not in out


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


def test_a_file_of_the_plan_nobody_wrote_is_written_not_installed(tmp_path):
    plan = {"structure": {"layout": ["calc.py"]}}
    hint = builder.missing_hint("ModuleNotFoundError: No module named 'calc'", tmp_path, plan)
    assert "NOT WRITTEN: calc.py" in hint and "NOT INSTALLED" not in hint
    both = builder.missing_hint(
        "ModuleNotFoundError: No module named 'calc'\nModuleNotFoundError: No module named 'httpx'", tmp_path, plan)
    assert "NOT WRITTEN: calc.py" in both and "NOT INSTALLED: httpx" in both
    (tmp_path / "calc.py").write_text("")
    assert builder.missing_hint("ModuleNotFoundError: No module named 'calc'", tmp_path, plan) == ""
