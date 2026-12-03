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
