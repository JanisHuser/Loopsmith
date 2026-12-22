import subprocess

import pytest

from app.core import store
from app.workspace import github
from tests.unit import gitrepo


@pytest.fixture
def projects(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path / "projects", raising=False)
    return tmp_path


@pytest.fixture
def original(tmp_path):
    """A local repository standing in for the GitHub repo that is cloned or forked."""
    (tmp_path / "original").mkdir()
    src = gitrepo.init(tmp_path / "original")
    gitrepo.commit(src, {"calc.py": "print(1)\n", "tests/test_calc.py": "def test_x():\n    pass\n"}, "init")
    return src


def test_create_project_forks_then_clones_the_fork(projects, original, monkeypatch):
    forked = []

    def fork_repo(url):
        forked.append(url)
        return str(original), "https://github.com/octo/calc.git"

    monkeypatch.setattr(github, "fork_repo", fork_repo)
    p = store.create_project("calc", "", {"mode": "fork", "url": " https://github.com/octo/calc "})
    ws = store.workspace(p["id"])
    assert forked == ["https://github.com/octo/calc"]
    assert (ws / "calc.py").exists()
    assert {k: p["repo"][k] for k in ("mode", "url", "upstream", "branch")} == {
        "mode": "fork", "url": str(original), "upstream": "https://github.com/octo/calc.git",
        "branch": "loopsmith/calc"}
    assert gitrepo.git(ws, "remote", "get-url", "origin") == str(original)  # pushes go to the fork
    assert gitrepo.git(ws, "remote", "get-url", "upstream") == "https://github.com/octo/calc.git"
    assert gitrepo.git(ws, "rev-parse", "--abbrev-ref", "HEAD") == "loopsmith/calc"


def test_create_project_clones_without_an_upstream(projects, original, monkeypatch):
    monkeypatch.setattr(github, "fork_repo", lambda url: pytest.fail("clone must not fork"))
    p = store.create_project("calc", "", {"mode": "clone", "url": str(original), "branch": "work"})
    assert p["repo"]["mode"] == "clone" and "upstream" not in p["repo"]
    assert (store.workspace(p["id"]) / "calc.py").exists()


@pytest.fixture
def worked_on(original):
    """The repo after an earlier Loopsmith project pushed its data to it."""
    data = '{"description": "old", "requirements": [{"id": "R1", "title": "old", "description": "old"}]}'
    plan = '{"stack": "Python", "contract": "calc.py", "tasks": []}'
    gitrepo.commit(original, {".loopsmith/requirements.json": data, ".loopsmith/REQUIREMENTS.md": "# old\n",
                              ".loopsmith/plan.json": plan, ".loopsmith/sessions/old.json": "{}"}, "old")
    return original


def test_importing_a_repo_resumes_its_loopsmith_data(projects, worked_on):
    p = store.create_project("calc", "mine", {"mode": "clone", "url": str(worked_on), "branch": "main"})
    assert p["plan"]["stack"] == "Python" and p["built"]
    assert (store.lsdir(p["id"]) / "sessions" / "old.json").exists()


def test_the_copy_of_the_requirements_an_older_loopsmith_left_is_no_source_and_goes(projects, worked_on):
    """The requirements are the files in docs/requirements/ and nothing else: a second place that holds them is a
    second truth."""
    p = store.create_project("calc", "mine", {"mode": "clone", "url": str(worked_on), "branch": "main"})
    assert p["requirements"] == [] and p["description"] == "mine" and "stories" not in p
    ls = store.lsdir(p["id"])
    assert not (ls / "requirements.json").exists() and not (ls / "REQUIREMENTS.md").exists()
    assert gitrepo.git(store.workspace(p["id"]), "status", "--porcelain") == ""  # the removal is committed


def test_a_save_writes_no_copy_of_the_requirements_into_the_repo(projects):
    p = store.create_project("calc", "a calculator")
    p["requirements"] = [{"id": "REQ-1", "title": "Add", "description": "adds", "acceptance_criteria": ["2 + 3 is 5"],
                          "verification": "automated", "priority": "must"}]
    p["tickets"] = [{"id": "TKT-1", "title": "t", "status": "ready"}]
    ls = store.lsdir(p["id"])
    (ls / "REQUIREMENTS.md").write_text("# what a branch from before brought\n")
    store.save(p)
    assert sorted(f.name for f in ls.iterdir() if f.is_file()) == ["tickets.json"]
    assert store.load(p["id"])["requirements"][0]["id"] == "REQ-1"  # the project's data keeps what it derived


def test_importing_fresh_leaves_out_the_loopsmith_data(projects, worked_on):
    p = store.create_project("calc", "new", {"mode": "clone", "url": str(worked_on), "branch": "main", "fresh": True})
    assert p["requirements"] == [] and p["description"] == "new"
    assert not (store.lsdir(p["id"]) / "sessions" / "old.json").exists()
    assert (store.workspace(p["id"]) / "calc.py").exists()  # the code stays
    assert gitrepo.git(store.workspace(p["id"]), "status", "--porcelain") == ""  # the removal is committed


def test_create_project_cleans_up_when_the_fork_fails(projects, monkeypatch):
    def fail(url):
        raise RuntimeError("GitHub fork failed: 403")

    monkeypatch.setattr(github, "fork_repo", fail)
    with pytest.raises(RuntimeError, match="403"):
        store.create_project("calc", "", {"mode": "fork", "url": "https://github.com/octo/calc"})
    assert not any((projects / "projects").glob("calc-*"))


def test_a_project_saved_with_sprints_loads_with_features(projects):
    import json
    p = store.create_project("calc", "")
    raw = json.loads((store.project_dir(p["id"]) / "project.json").read_text())
    raw["plan"] = {"sprints": [{"id": "S0", "goal": "arch", "status": "done", "requirements": [], "after": []}],
                   "tasks": [{"id": "T1", "sprint": "S0"}]}
    raw["tickets"] = [{"id": "TKT-1", "sprint": "S0", "status": "done", "history": []}]
    (store.project_dir(p["id"]) / "project.json").write_text(json.dumps(raw))
    q = store.load(p["id"])
    assert [x["id"] for x in q["plan"]["features"]] == ["F0"] and "sprints" not in q["plan"]
    assert q["plan"]["tasks"][0]["feature"] == "F0" and q["tickets"][0]["feature"] == "F0"


def test_archiving_keeps_the_project_and_marks_it_in_the_list(projects):
    p = store.create_project("calc", "")
    assert store.list_projects()[0]["archived"] is False
    store.set_archived(p["id"], True)
    row = store.list_projects()[0]
    assert row["archived"] is True and row["waiting"] == 0
    assert store.load(p["id"])["name"] == "calc"
    store.set_archived(p["id"], False)
    assert store.list_projects()[0]["archived"] is False


def test_deleting_a_project_removes_its_folder(projects):
    keep = store.create_project("keep", "")
    gone = store.create_project("gone", "")
    store.delete_project(gone["id"])
    assert not store.project_dir(gone["id"]).exists()
    assert [r["id"] for r in store.list_projects()] == [keep["id"]]


def test_deleting_a_missing_project_is_not_found(projects):
    with pytest.raises(FileNotFoundError):
        store.delete_project("nope-123456")
    with pytest.raises(ValueError):
        store.delete_project("../outside")


def test_damaged_event_lines_are_skipped_and_still_scrubbed(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "project_dir", lambda pid: tmp_path)
    log = tmp_path / "events.jsonl"
    log.write_bytes(b'{"kind": "a"}\n' + b"\0" * 40 + b'{"kind": "b", "session": "s1"}\n{"kind": "c"}\n')
    size = log.stat().st_size
    evs, offset = store.read_events("p", 0)
    assert [e["kind"] for e in evs] == ["a", "b", "c"] and offset == size
    store._scrub_events("p", "s1")
    evs, offset = store.read_events("p", 0)
    assert [e["kind"] for e in evs] == ["a", "c"] and offset == size


def test_a_new_project_ignores_run_output(projects):
    p = store.create_project("calc", "")
    ws = store.workspace(p["id"])
    for name in (".coverage", "htmlcov/index.html", "recipes.db", ".ruff_cache/x"):
        (ws / name).parent.mkdir(parents=True, exist_ok=True)
        (ws / name).write_text("x")
    (ws / "app.py").write_text("print(1)\n")
    store.git_commit(p["id"], "TKT-1: work")
    tracked = subprocess.run(["git", "ls-files"], cwd=ws, capture_output=True, text=True).stdout.split()
    assert "app.py" in tracked and not {".coverage", "htmlcov/index.html", "recipes.db", ".ruff_cache/x"} & set(tracked)


def test_nothing_is_written_while_only_reading(projects):
    # the web process serves reads inside reads_only: the engine is the only writer of data/
    p = store.create_project("calc", "")
    with store.reads_only():
        for write in (lambda: store.save(p), lambda: store.emit(p["id"], "info", "x"),
                      lambda: store.save_session(p["id"], {"id": "s1"}), lambda: store.git_commit(p["id"], "m")):
            with pytest.raises(RuntimeError, match="only reads"):
                write()
        assert store.load(p["id"])["name"] == "calc"  # reading is what it is for
    store.emit(p["id"], "info", "after it, writing works again")


def test_the_event_log_can_be_read_page_by_page(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("log", "x")
    for i in range(7):
        store.emit(p["id"], "info", f"e{i}")
    with open(store.project_dir(p["id"]) / "events.jsonl", "ab") as fh:
        fh.write(b"{damaged\n")
    store.emit(p["id"], "info", "e7")
    seen, off = [], 0
    while page := store.read_events_page(p["id"], off, 3)[0]:
        seen += [e["text"] for e in page if e["text"].startswith("e")]
        off = store.read_events_page(p["id"], off, 3)[1]
    assert seen == [f"e{i}" for i in range(8)]  # all of it, in order, the damaged line skipped
    assert store.read_events_page(p["id"], off, 3) == ([], off)



def test_a_file_is_replaced_whole_or_not_at_all(tmp_path, monkeypatch):
    f = tmp_path / "project.json"
    f.write_text("old")
    synced = []
    monkeypatch.setattr(store.os, "fsync", lambda fd: synced.append(fd))
    store.write_whole(f, "new")
    assert f.read_text() == "new" and synced and list(tmp_path.iterdir()) == [f]

    def fails(fd):
        raise OSError("disk full")
    monkeypatch.setattr(store.os, "fsync", fails)
    with pytest.raises(OSError):
        store.write_whole(f, "half")
    assert f.read_text() == "new"  # what was there stays


def test_one_damaged_project_or_chat_does_not_take_the_others_away(monkeypatch, tmp_path):
    """The PC is switched off every evening: a project.json or a chat cut off in the middle made the engine's start
    (resume.recover lists the projects) and the chat list fail."""
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    good, bad = store.create_project("good", "test"), store.create_project("bad", "test")
    (store.project_dir(bad["id"]) / "project.json").write_text('{"id": "bad", "na')
    assert [r["id"] for r in store.list_projects()] == [good["id"]]
    s = store.create_session(good["id"], "requirements")
    d = store.main_workspace(good["id"]) / store.LS / "sessions"
    (d / "zz-torn.json").write_text('{"id": "zz-torn", "mess')
    assert [x["id"] for x in store.list_sessions(good["id"])] == [s["id"]]
