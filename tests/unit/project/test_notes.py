from types import SimpleNamespace

import pytest

from app.project import notes
from app.core import store


@pytest.fixture
def ws(tmp_path, monkeypatch):
    """A project workspace in tmp_path; commits are recorded instead of run."""
    monkeypatch.setattr(store, "workspace", lambda pid: tmp_path)
    monkeypatch.setattr(store, "lsdir", lambda pid: tmp_path / store.LS)
    commits: list[str] = []
    monkeypatch.setattr(store, "git_commit", lambda pid, msg: commits.append(msg))
    monkeypatch.setattr(notes, "_migrated", set())
    return SimpleNamespace(path=tmp_path, commits=commits)


def test_notes_live_in_the_code(ws):
    assert notes.write("p", "Auth decision!", "# Auth\n\nUse tokens.") == "auth-decision.md"
    assert (ws.path / "docs/notes/auth-decision.md").read_text() == "# Auth\n\nUse tokens."
    assert [n["path"] for n in notes.list_("p")] == ["docs/notes/auth-decision.md"]
    assert notes.read("p", "auth-decision") == "# Auth\n\nUse tokens."
    assert ws.commits == ["notes: auth-decision.md"]


def test_write_without_commit_and_delete(ws):
    notes.write("p", "a", "x", commit=False)
    assert ws.commits == []
    notes.delete("p", "a.md")
    assert notes.list_("p") == []
    assert ws.commits == ["notes: remove a.md"]


def test_old_knowledge_folder_moves_once(ws):
    old = ws.path / store.LS / "knowledge"
    old.mkdir(parents=True)
    (old / ".gitkeep").touch()
    (old / "glossary.md").write_text("terms")
    (old / "api.md").write_text("old api")
    (ws.path / "docs/notes").mkdir(parents=True)
    (ws.path / "docs/notes/api.md").write_text("new api")  # already there: not overwritten
    assert notes.migrate("p") == ["glossary.md"]
    assert (ws.path / "docs/notes/glossary.md").read_text() == "terms"
    assert (ws.path / "docs/notes/api.md").read_text() == "new api"
    assert (old / "api.md").exists()  # kept, so nothing is lost
    assert len(ws.commits) == 1 and "docs/notes/" in ws.commits[0]
    assert notes.migrate("p") == []  # once per project


def test_empty_old_folder_is_removed(ws):
    old = ws.path / store.LS / "knowledge"
    old.mkdir(parents=True)
    (old / ".gitkeep").touch()
    assert notes.migrate("p") == []
    assert not old.exists()
    assert ws.commits == []


def test_context_inlines_until_the_limit(ws):
    assert notes.context("p") == ""
    notes.write("p", "a", "A" * 50, commit=False)
    notes.write("p", "b", "B" * 50, commit=False)
    ctx = notes.context("p", limit=60)
    assert "### docs/notes/a.md\n" + "A" * 50 in ctx
    assert "docs/notes/b.md (not inlined; read_file docs/notes/b.md)" in ctx


def test_the_codebase_analysis_comes_first_and_always_in_full(ws):
    notes.write("p", "aaa", "x" * 50)
    notes.write("p", notes.ANALYSIS, "# Codebase analysis\n" + "y" * 300)
    ctx = notes.context("p", limit=100)
    assert ctx.index("docs/notes/codebase-analysis.md") < ctx.index("docs/notes/aaa.md")
    assert "y" * 300 in ctx  # inlined although it is over the limit
    assert "x" * 50 in ctx  # the other notes still get the whole limit
