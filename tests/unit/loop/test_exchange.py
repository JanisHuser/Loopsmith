import pytest

from app.core import plugins, store
from app.core.plugins import Import, Loaded, Plugin, Requirement
from app.loop import delivery, exchange, runner
from app.workspace import branches, github

from ..gitrepo import git


class Both(Plugin):
    folder = "docs/other"

    def __init__(self):
        self.files, self.runs = {"a/b.md": "one"}, []

    def read(self, run):
        return Import([Requirement("r", "Adds", ["works"])])

    def write(self, run):
        self.runs.append(run)
        return self.files


@pytest.fixture
def both(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path / "projects", raising=False)
    pid = store.create_project("p", "x")["id"]
    plugin = Both()
    monkeypatch.setattr(plugins, "active", lambda _pid: [Loaded("both", tmp_path, False, plugin)])
    store.mutate(pid, lambda p: p.update(plugins={"both": {"options": {}}}))
    store.git_commit(pid, "switched on")
    return pid, plugin


def test_a_preview_changes_nothing(both):
    pid, _ = both
    assert exchange.take(pid, "both", save=False)["created"] == ["REQ-1 Adds"]
    assert store.load(pid)["requirements"] == []
    exchange.take(pid, "both", save=True)
    assert store.load(pid)["requirements"][0]["title"] == "Adds"
    assert git(store.workspace(pid), "log", "-1", "--format=%s").strip() == "import from both"


def test_requirements_are_not_imported_under_a_running_loop(both, monkeypatch):
    monkeypatch.setattr(runner, "is_running", lambda pid: True)
    with pytest.raises(ValueError, match="stop the loop"):
        exchange.take(both[0], "both", save=True)


def test_a_source_that_fails_says_why(both, monkeypatch):
    monkeypatch.setattr(both[1], "read", lambda run: 1 / 0)
    with pytest.raises(ValueError, match="division"):
        exchange.take(both[0], "both", save=False)
    with pytest.raises(ValueError, match="not switched on"):
        exchange.take(both[0], "other", save=False)


def test_a_delivery_writes_the_export_and_pushes_it_along(both, monkeypatch):
    pid, plugin = both
    ws = store.workspace(pid)
    store.mutate(pid, lambda p: p["repo"].update(url="https://github.com/o/r", auto_push=True, branch="main"))
    branches.ensure_dev(ws)
    pushed = []
    monkeypatch.setattr(github, "push", lambda ws, *a: pushed.append((ws / "docs/other/a/b.md").read_text()) or (0, ""))
    before = branches.head(ws)
    assert delivery.deliver(pid, "F1") and pushed == ["one"]
    assert plugin.runs[0].published and plugin.runs[0].commit == before
    assert not git(ws, "status", "--porcelain").strip()


def test_files_it_no_longer_writes_are_removed_and_others_stay(both):
    pid, plugin = both
    own = store.workspace(pid) / "docs/other/mine.md"
    exchange.give_one(pid, "both")
    own.write_text("the user's")
    plugin.files = {"c.md": "two"}
    assert exchange.give_one(pid, "both") == ["docs/other/c.md"]
    assert own.exists() and not (own.parent / "a/b.md").exists()


@pytest.mark.parametrize("bad", ["../x.md", "/tmp/x.md", "link/x.md"])
def test_a_sink_stays_in_its_folder(both, bad, tmp_path):
    pid, plugin = both
    folder = store.workspace(pid) / "docs/other"
    folder.mkdir(parents=True)
    (folder / "link").symlink_to(tmp_path)
    plugin.files = {"ok.md": "", bad: "x"}
    assert exchange.give(pid, published=False) == []  # reported, and the delivery goes on
    assert not (folder / "ok.md").exists() and not (tmp_path / "x.md").exists()
    assert any("outside docs/other" in e["text"] for e in store.read_events(pid, 0)[0])


def test_an_export_on_request_knows_that_nothing_was_pushed(both):
    pid, plugin = both
    exchange.give_one(pid, "both")
    assert not plugin.runs[0].published
