import subprocess

import pytest

from app.agents import base
from app.agents.merger import Merger

from ..gitrepo import commit, git, init


@pytest.fixture
def conflicted(tmp_path):
    """A repo stopped in a merge: main and `feature` both changed app.py."""
    init(tmp_path)
    commit(tmp_path, {"app.py": "x = 1\n", "other.py": "o\n"}, "base")
    git(tmp_path, "checkout", "-q", "-b", "feature")
    commit(tmp_path, {"app.py": "x = 2\n"}, "feature: two")
    git(tmp_path, "checkout", "-q", "main")
    commit(tmp_path, {"app.py": "x = 3\n"}, "main: three")
    subprocess.run(["git", "merge", "feature"], cwd=tmp_path, capture_output=True)
    return tmp_path


def test_brief_names_the_branches_the_files_and_each_sides_commits(conflicted):
    text = Merger("p", conflicted, "feature", "main", ["app.py"]).task()
    assert "Merging feature into main" in text and "- app.py" in text
    ours, theirs = text.split("Commits on feature (theirs)")
    assert "main: three" in ours and "feature: two" in theirs and "feature: two" not in ours


def test_the_agent_may_write_only_the_conflicted_files(conflicted, monkeypatch):
    seen = {}

    def agent(pid, role, system, task, tb, **kw):
        seen.update(role=role, system=system, tools=[s["function"]["name"] for s in tb.schemas])
        assert tb.execute("write_file", {"path": "app.py", "content": "x = 5\n"})[0].startswith("wrote")
        assert tb.execute("write_file", {"path": "other.py", "content": "z\n"})[0].startswith("error: not allowed")
        return {"ok": True, "result": "combined"}

    monkeypatch.setattr(base, "run_agent", agent)
    res = Merger("p", conflicted, "feature", "main", ["app.py"]).run()
    assert res["result"] == "combined" and seen["role"] == "merger" and "merge engineer" in seen["system"]
    assert "run_command" not in seen["tools"] and "finish" in seen["tools"]
    assert (conflicted / "app.py").read_text() == "x = 5\n" and (conflicted / "other.py").read_text() == "o\n"


def test_a_repair_run_is_told_what_no_longer_parses(conflicted):
    assert "no longer parse" not in Merger("p", conflicted, "feature", "main", ["app.py"]).task()
    text = Merger("p", conflicted, "feature", "main", ["app.py"], problems="- app.py: line 1: unexpected indent").task()
    assert "these files no longer parse" in text and "- app.py: line 1: unexpected indent" in text
