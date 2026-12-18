import pytest

from app.core import store, usage
from app.domain import metrics, runs


@pytest.fixture
def pid(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path)
    monkeypatch.setattr(runs, "_counters", {})
    (tmp_path / "calc").mkdir()
    return "calc"


def test_a_run_is_recorded_with_its_calls_tools_and_outcome(pid, monkeypatch):
    monkeypatch.setattr(usage, "PROJECTS_DIR", store.PROJECTS_DIR)
    run = runs.begin(pid, "builder:TKT-3", {"iteration": 0})
    meter = {"pid": pid, "role": "builder:TKT-3", "tally": run["tally"]}
    usage.record(meter, model="qwen", prompt=1000, completion=50, ms=900, estimated=False)
    usage.record(meter, model="qwen", prompt=1200, completion=70, ms=1100, estimated=False)
    for tool, err in (("read_file", False), ("finish", True), ("finish", False)):
        usage.record_tool(meter, tool=tool, ms=5, output=10, error=err)
    row = runs.end(run, {"ok": True, "tool": "finish", "result": "done"}, "finish")
    assert row["id"] == "R-1" and row["ticket"] == "TKT-3" and row["group"] == "builder"
    assert (row["calls"], row["prompt"], row["completion"], row["models"]) == (2, 2200, 120, {"qwen": 2})
    assert (row["steps"], row["finishes"], row["refused"], row["tool_errors"]) == (3, 2, 1, 1)
    assert row["outcome"] == "finished" and runs.read(pid) == [row]


def test_ids_go_on_after_a_restart(pid, monkeypatch):
    runs.end(runs.begin(pid, "reviewer", {}), None, "submit_verdict")
    monkeypatch.setattr(runs, "_counters", {})  # the engine started again
    assert runs.begin(pid, "reviewer", {})["id"] == "R-2"


@pytest.mark.parametrize("res,terminal,how", [
    ({"ok": True, "tool": "finish"}, "finish", "finished"),
    ({"ok": False, "tool": None, "result": "stopped by user"}, "finish", "stopped"),
    ({"ok": False, "tool": None, "result": "step limit (40) reached", "step_limit": True}, "finish", "step_limit"),
    ({"ok": False, "tool": None, "result": "agent stopped calling tools"}, "finish", "failed"),
    ({"ok": True, "tool": None, "result": "hello"}, "", "finished"),  # a chat's turn
    (None, "finish", "error")])
def test_how_a_run_ended(res, terminal, how):
    assert runs.outcome(res, terminal) == how


def test_metrics_roll_runs_up_by_group_and_ticket(pid):
    rows = [{"group": "builder", "ticket": "TKT-1", "calls": 10, "prompt": 5000, "finishes": 3, "refused": 2,
             "seconds": 60, "outcome": "finished"},
            {"group": "builder", "ticket": "TKT-1", "calls": 30, "prompt": 15000, "finishes": 1, "refused": 1,
             "seconds": 100, "outcome": "step_limit"},
            {"group": "reviewer", "ticket": "", "calls": 2, "prompt": 800, "outcome": "finished"}]
    p = {"id": pid, "tickets": [{"id": "TKT-1", "budget": {"runs": 1, "failures": 2, "grants": []}}]}
    m = metrics.summary(p, rows)
    assert m["total"]["runs"] == 3 and m["total"]["calls"] == 42
    b = m["by_group"]["builder"]
    assert b["refused_share"] == 0.75 and b["prompt_per_call"] == 500 and b["outcomes"] == {"finished": 1,
                                                                                            "step_limit": 1}
    assert m["by_ticket"]["TKT-1"]["budget"] == {"runs": 1, "failures": 2, "grants": 0}
    assert "" not in m["by_ticket"] and metrics.summary(p, [])["total"]["refused_share"] == 0.0
