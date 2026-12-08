import subprocess

from app.workspace import history


def git(ws, *args):
    return subprocess.run(["git", *args], cwd=ws, capture_output=True, text=True, check=True).stdout


def repo(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    git(ws, "init", "-q", "-b", "main")
    git(ws, "config", "user.email", "t@localhost")
    git(ws, "config", "user.name", "t")
    (ws / "app.py").write_text("print(1)\n")
    git(ws, "add", "-A")
    git(ws, "commit", "-qm", "app")
    (ws / ".loopsmith" / "sessions").mkdir(parents=True)
    (ws / ".loopsmith/sessions/s1.json").write_text('{"secret": "chat text"}')
    git(ws, "add", "-A")
    git(ws, "commit", "-qm", "session ask: hi")
    (ws / "app.py").write_text("print(2)\n")
    (ws / ".loopsmith/sessions/s1.json").write_text('{"secret": "more chat text"}')
    git(ws, "add", "-A")
    git(ws, "commit", "-qm", "work and chat")
    return ws


def test_purge_removes_the_file_from_every_local_commit(tmp_path):
    ws = repo(tmp_path)
    git(ws, "branch", "feature")
    (ws / ".loopsmith/sessions/s1.json").unlink()
    git(ws, "commit", "-qam", "session: remove s1")
    assert history.purge(ws, ".loopsmith/sessions/s1.json") == ""
    assert not history.in_history(ws, ".loopsmith/sessions/s1.json")
    log = git(ws, "log", "--all", "--format=%s").splitlines()
    assert log == ["work and chat", "app"]  # the chat-only commits are gone, the rest stays
    assert git(ws, "show", "main:app.py") == "print(2)\n"
    assert "chat text" not in git(ws, "rev-list", "--all", "--objects")
    assert subprocess.run(["git", "grep", "chat text", *git(ws, "rev-list", "--all").split()], cwd=ws,
                          capture_output=True).returncode == 1


def test_subjects_that_quote_the_file_are_renamed(tmp_path):
    ws = repo(tmp_path)
    (ws / "app.py").write_text("print(3)\n")
    git(ws, "commit", "-qam", "session ask: hi", "-m", "body stays")  # also changed code: the commit stays
    assert history.purge(ws, ".loopsmith/sessions/s1.json", {"session ask: hi": "session ask: (deleted chat)"}) == ""
    assert git(ws, "log", "-1", "--format=%s%n%b").split("\n")[:2] == ["session ask: (deleted chat)", "body stays"]
    assert "session ask: hi" not in git(ws, "log", "--all", "--format=%s")


def test_a_file_never_committed_needs_nothing(tmp_path):
    ws = repo(tmp_path)
    assert history.purge(ws, ".loopsmith/sessions/other.json") == ""


def test_pushed_history_is_not_rewritten(tmp_path):
    ws = repo(tmp_path)
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    git(ws, "remote", "add", "origin", str(remote))
    git(ws, "push", "-q", "origin", "main")
    before = git(ws, "rev-parse", "main")
    note = history.purge(ws, ".loopsmith/sessions/s1.json")
    assert "pushed to the remote" in note and git(ws, "rev-parse", "main") == before
