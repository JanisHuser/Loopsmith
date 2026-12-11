import pytest

from app.agents import builder
from app.core import store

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


def test_the_builder_has_the_tool(project):
    tb, _ = builder.toolbox(project)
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


VENDOR_TEST = "import pytest\nfrom app.services.vendor_service import VendorService\n\ndef test_x():\n    pass\n"


def test_a_worker_removes_a_unit_test_file_that_duplicates_another(project, monkeypatch):
    from app.project import tickets
    monkeypatch.setattr(store, "emit", lambda *a, **k: None)
    p = store.load(project)
    t = tickets.add(p, "F1", "vendor tests")
    store.save(p)
    ws = store.workspace(project)
    (ws / "tests").mkdir()
    (ws / "tests" / "test_vendor.py").write_text(VENDOR_TEST)
    (ws / "tests" / "test_vendor_fixed.py").write_text(VENDOR_TEST.replace("test_x", "test_y"))
    remove = builder.remove_duplicate_test_hook(project, f"builder:{t['id']}", ("ticket", t["id"]))
    out = remove("tests/test_vendor_fixed.py", "tests/test_vendor.py", "expects dicts, the API passes models")
    assert out.startswith("removed tests/test_vendor_fixed.py") and not (ws / "tests" / "test_vendor_fixed.py").exists()
    note = tickets.get(store.load(project), t["id"])["comments"][-1]
    assert note["by"] == f"builder:{t['id']}" and "duplicate of tests/test_vendor.py" in note["text"]
    assert "app.services.vendor_service" in note["text"] and "expects dicts" in note["text"]


@pytest.mark.parametrize("gone, kept, files, error", [
    ("tests/test_a.py", "tests/test_a.py", {"tests/test_a.py": VENDOR_TEST}, "the same file"),
    ("tests/test_a.py", "tests/test_b.py", {"tests/test_a.py": VENDOR_TEST}, "is no file"),
    ("app/vendor.py", "tests/test_a.py", {"app/vendor.py": VENDOR_TEST, "tests/test_a.py": VENDOR_TEST},
     "only a unit test file"),
    (".loopsmith/acceptance/test_r.py", "tests/test_a.py",
     {".loopsmith/acceptance/test_r.py": VENDOR_TEST, "tests/test_a.py": VENDOR_TEST}, "only a unit test file"),
    ("tests/test_a.py", "tests/test_b.py",
     {"tests/test_a.py": VENDOR_TEST, "tests/test_b.py": "import pytest\nfrom app.recipes import Recipe\n"},
     "no project module in common"),
    ("../x/test_a.py", "tests/test_a.py", {"tests/test_a.py": VENDOR_TEST}, "is no file"),
])
def test_only_a_real_duplicate_test_can_be_removed(project, gone, kept, files, error):
    ws = store.workspace(project)
    for rel, text in files.items():
        (ws / rel).parent.mkdir(parents=True, exist_ok=True)
        (ws / rel).write_text(text)
    out = builder.remove_duplicate_test_hook(project, "builder:TKT-1", None)(gone, kept, "contradicts")
    assert out.startswith("error:") and error in out
    assert all((ws / rel).exists() for rel in files)


def test_a_reason_is_required_to_remove_a_duplicate_test(project):
    ws = store.workspace(project)
    (ws / "tests").mkdir()
    for name in ("test_a.py", "test_b.py"):
        (ws / "tests" / name).write_text(VENDOR_TEST)
    out = builder.remove_duplicate_test_hook(project, "builder:TKT-1", None)("tests/test_a.py", "tests/test_b.py", " ")
    assert out.startswith("error: say how") and (ws / "tests" / "test_a.py").exists()


def test_the_builder_can_remove_duplicate_tests(project):
    tb, _ = builder.toolbox(project)
    assert "remove_duplicate_test" in tb.names
