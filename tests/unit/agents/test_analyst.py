import pytest

from app.agents import base
from app.agents.analyst import Analyst
from app.core import store
from app.project import skills

ANALYSIS = "## Purpose\nA calculator.\n" + "## Layout\n- calc.py: the CLI\n" * 20


@pytest.fixture
def pid(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("calc", "a calculator")
    (store.workspace(p["id"]) / "calc.py").write_text("print(1)\n")
    return p["id"]


def test_analyst_reads_read_only_and_returns_what_it_saved(pid, monkeypatch):
    seen = {}

    def agent(pid_, role, system, task, tb, **kw):
        seen.update(role=role, task=task, mode=tb.mode, tools=[s["function"]["name"] for s in tb.schemas])
        assert "too short" in tb.execute("save_analysis", {"content": "tiny"})[0]
        assert tb.execute("save_analysis", {"content": ANALYSIS})[0].startswith("saved")
        return {"ok": True, "result": "analysed"}

    monkeypatch.setattr(base, "run_agent", agent)
    res, text = Analyst(pid, "- Files: 1").analyse()
    assert (res["result"], text) == ("analysed", ANALYSIS.strip())
    assert seen["role"] == "analyst" and seen["mode"] == "reviewer"
    assert "write_file" not in seen["tools"] and "edit_file" not in seen["tools"]
    assert "INVENTORY" in seen["task"] and "- Files: 1" in seen["task"]


def test_analyst_returns_nothing_when_it_never_saved(pid, monkeypatch):
    monkeypatch.setattr(base, "run_agent", lambda *a, **k: {"ok": False, "result": "gave up"})
    assert Analyst(pid, "").analyse() == ({"ok": False, "result": "gave up"}, "")


def test_the_prompt_asks_for_facts_not_a_new_architecture():
    text = skills.text("codebase-analysis")
    assert "Do not propose a new architecture" in text
    for section in ("## Architecture", "## Tests", "## Conventions", "## Where new code goes"):
        assert section in text
