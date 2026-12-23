import json

from app.core import usage


def _write(tmp_path, pid, rows):
    d = tmp_path / pid
    d.mkdir(parents=True)
    (d / "usage.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))


def test_overall_sums_all_projects_per_window_and_model(tmp_path, monkeypatch):
    monkeypatch.setattr(usage, "PROJECTS_DIR", tmp_path)
    monkeypatch.setenv("PRICE_INPUT_PER_M", "1")
    monkeypatch.setenv("PRICE_OUTPUT_PER_M", "2")
    now = 1_000_000.0
    row = {"prompt": 1_000_000, "completion": 500_000, "ms": 1000}
    _write(tmp_path, "a", [{**row, "t": now - 60, "model": "m1"}, {**row, "t": now - 7200, "model": "m1"}])
    _write(tmp_path, "b", [{**row, "t": now - 200_000, "model": "m2"}])
    out = usage.overall(now)
    assert [out["windows"][w]["calls"] for w in ("hour", "day", "all")] == [1, 2, 3]
    assert out["windows"]["hour"]["cost"]["api"] == 2.0  # 1M in at 1 + 0.5M out at 2
    assert out["by_model"]["m1"]["calls"] == 2 and out["by_project"]["b"]["prompt"] == 1_000_000


def test_overall_without_projects(tmp_path, monkeypatch):
    monkeypatch.setattr(usage, "PROJECTS_DIR", tmp_path / "missing")
    assert usage.overall()["windows"]["all"]["calls"] == 0


def test_by_tool_spreads_each_prompt_over_its_parts_and_counts_the_tool_calls(tmp_path, monkeypatch):
    monkeypatch.setattr(usage, "PROJECTS_DIR", tmp_path)
    (tmp_path / "p").mkdir()
    meter = {"pid": "p", "role": "builder:TKT-1", "iteration": 0,
             "context": {usage.INSTRUCTIONS: 300, usage.REPLIES: 100, "read_file": 600}}
    usage.record(meter, model="m", prompt=2000, completion=50, ms=100, estimated=False)
    usage.record({"pid": "p", "role": "qa:TKT-1"}, model="m", prompt=500, completion=5, ms=10, estimated=False)
    usage.record_tool(meter, tool="read_file", ms=40, output=600, error=False)
    usage.record_tool(meter, tool="edit_file", ms=5, output=10, error=True)
    rows = {(r["agent"], r["tool"]): r for r in usage.summary("p")["by_tool"]}
    assert rows[("builder", "read_file")] == {"agent": "builder", "tool": "read_file", "calls": 1, "errors": 0,
                                              "ms": 40, "output": 600, "prompt": 1200}
    assert rows[("builder", usage.INSTRUCTIONS)]["prompt"] == 600 and rows[("builder", usage.REPLIES)]["prompt"] == 200
    assert rows[("builder", "edit_file")]["errors"] == 1 and rows[("builder", "edit_file")]["prompt"] == 0
    assert rows[("qa", usage.UNTRACKED)]["prompt"] == 500  # recorded before the breakdown existed
    assert usage.summary("p")["by_tool"][0]["tool"] == "read_file"  # largest prompt share first


def test_reset_forgets_the_model_and_tool_calls_of_one_project(tmp_path, monkeypatch):
    monkeypatch.setattr(usage, "PROJECTS_DIR", tmp_path)
    row = {"t": 1.0, "model": "m", "prompt": 10, "completion": 5, "ms": 100}
    _write(tmp_path, "a", [row])
    _write(tmp_path, "b", [row])
    (tmp_path / "a" / "tools.jsonl").write_text(json.dumps({"t": 1.0, "tool": "read_file"}) + "\n")
    usage.reset("a")
    assert not (tmp_path / "a" / "usage.jsonl").exists() and not (tmp_path / "a" / "tools.jsonl").exists()
    assert usage.overall()["by_project"] == {"b": usage.overall()["by_project"]["b"]}  # b keeps its statistics
    usage.reset("a")  # nothing to reset: no error
    usage.record({"pid": "a", "role": "builder"}, model="m", prompt=1, completion=1, ms=1, estimated=False)
    assert usage.overall()["by_project"]["a"]["calls"] == 1  # counting starts from zero


def test_a_damaged_line_does_not_break_the_summary(tmp_path, monkeypatch):
    """A power loss left NULs in usage.jsonl; the report after every QA round, and with it the loop, failed on it."""
    monkeypatch.setattr(usage, "PROJECTS_DIR", tmp_path)
    row = {"t": 1.0, "model": "m", "prompt": 10, "completion": 5, "ms": 100, "role": "builder:T1"}
    _write(tmp_path, "a", [row])
    with open(tmp_path / "a" / "usage.jsonl", "ab") as f:
        f.write(b"\0" * 64 + b"\n" + json.dumps(row).encode() + b"\n")
    assert usage.summary("a")["total"]["calls"] == 2
    assert usage.overall(2.0)["windows"]["all"]["calls"] == 2


def test_what_the_runs_on_one_stub_cost(tmp_path, monkeypatch):
    monkeypatch.setattr(usage, "PROJECTS_DIR", tmp_path)
    row = {"prompt": 900, "completion": 100, "ms": 2000, "t": 1.0, "model": "m"}
    _write(tmp_path, "a", [{**row, "role": "leaf:mod.py:double"}, {**row, "role": "builder:mod.py:double"},
                           {**row, "role": "leaf:mod.py:quad"}, {**row, "role": "planning"}])
    assert usage.of("a", "mod.py:double") == {"calls": 2, "tokens": 2000, "seconds": 4.0}
    assert usage.of("a", "mod.py:none") == {"calls": 0, "tokens": 0, "seconds": 0.0}


def test_a_failed_call_is_counted_with_its_time_and_marked(monkeypatch, tmp_path):
    monkeypatch.setattr(usage, "PROJECTS_DIR", tmp_path)
    (tmp_path / "p").mkdir()
    usage.record({"pid": "p", "role": "leaf:a.py:x"}, model="m", prompt=10, completion=5, ms=1000, estimated=False)
    usage.record({"pid": "p", "role": "leaf:a.py:x"}, model="m", prompt=0, completion=0, ms=3000, estimated=False,
                 failed=True)
    got = usage.summary("p")
    assert (got["total"]["calls"], got["total"]["ms"], got["failed_calls"]) == (2, 4000, 1)
