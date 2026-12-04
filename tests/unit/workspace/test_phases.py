import socket
import sys

from app.workspace import phases

PY = sys.executable


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def test_run_tests_without_command_is_skipped(tmp_path):
    r = phases.run_tests(tmp_path, {"test": {"command": ""}})
    assert r["skipped"] and r["passed"] is None


def test_run_tests_reports_pass_and_fail(tmp_path):
    assert phases.run_tests(tmp_path, {"test": {"command": "true"}})["passed"] is True
    r = phases.run_tests(tmp_path, {"test": {"command": "echo boom; exit 3"}})
    assert r["passed"] is False and r["exit"] == 3 and "boom" in r["output"]


def test_run_app_smoke_only(tmp_path):
    r = phases.run_app(tmp_path, {"smoke": "echo hello"})
    assert r["passed"] and r["stage"] == "ok" and "hello" in r["output"]
    r = phases.run_app(tmp_path, {"smoke": "echo nope; exit 2"})
    assert not r["passed"] and r["stage"] == "smoke"


def test_run_app_nothing_to_run_is_skipped(tmp_path):
    assert phases.run_app(tmp_path, {})["skipped"]


def test_run_app_starts_waits_smokes_and_stops(tmp_path):
    port = free_port()
    (tmp_path / "index.html").write_text("hi")
    run = {"start": f"{PY} -m http.server {port} --bind 127.0.0.1",
           "ready": f"{PY} -c \"import urllib.request;urllib.request.urlopen('http://127.0.0.1:{port}/')\"",
           "smoke": f"{PY} -c \"import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:{port}/index.html').read().decode())\""}
    r = phases.run_app(tmp_path, run, ready_timeout=20, smoke_timeout=20)
    assert r["passed"], r
    assert "hi" in r["output"]
    assert not port_open(port), "the app must be stopped after the run phase"


def test_run_app_reports_a_crash_at_start(tmp_path):
    r = phases.run_app(tmp_path, {"start": "echo starting; exit 7", "ready": "false"}, ready_timeout=5)
    assert not r["passed"] and r["stage"] == "start"
    assert "starting" in r["log"]


def test_run_app_reports_not_ready(tmp_path):
    r = phases.run_app(tmp_path, {"start": "sleep 30", "ready": "false"}, ready_timeout=2)
    assert not r["passed"] and r["stage"] == "ready"


def test_parse_coverage_formats():
    assert phases._parse_coverage('{"totals": {"percent_covered": 81.234}}') == 81.2
    assert phases._parse_coverage('{"total": {"lines": {"pct": 64.5}}}') == 64.5
    assert phases._parse_coverage("") is None
    assert phases._parse_coverage("not json") is None


def test_parse_coverage_unknown_percentage():
    # istanbul/c8 write "Unknown" when no lines were instrumented; that is no data, not a crash
    assert phases._parse_coverage('{"total": {"lines": {"total": 0, "pct": "Unknown"}}}') is None
    assert phases._parse_coverage('{"total": {"lines": {"pct": "72.5"}}}') == 72.5
    assert phases._parse_coverage('{"total": {}}') is None
    assert phases._parse_coverage('{"totals": {"percent_covered": null}}') is None
    assert phases._parse_coverage("[1, 2]") is None


def test_coverage_wrap_only_for_known_runners():
    assert phases._coverage_wrap("python3 -m pytest -q", "/tmp/x")[1] == "py"
    assert phases._coverage_wrap("npm test", "/tmp/x")[1] == "js"
    assert phases._coverage_wrap("make check", "/tmp/x") == ("make check", None)


def test_run_app_runs_the_after_ready_step_while_the_app_is_up(tmp_path):
    port = free_port()
    (tmp_path / "index.html").write_text("hi")
    run = {"start": f"{PY} -m http.server {port} --bind 127.0.0.1",
           "ready": f"{PY} -c \"import urllib.request;urllib.request.urlopen('http://127.0.0.1:{port}/')\"",
           "smoke": "echo smoked"}
    after = f"{PY} -c \"import urllib.request;print('GOT', urllib.request.urlopen('http://127.0.0.1:{port}/').read())\""
    r = phases.run_app(tmp_path, run, ready_timeout=20, smoke_timeout=20, after_ready=after)
    assert r["passed"], r
    assert "GOT b'hi'" in r["after_ready"] and "GOT" not in r["output"] and "smoked" in r["output"]
    assert not port_open(port)


def test_a_failing_after_ready_step_does_not_fail_the_run(tmp_path):
    r = phases.run_app(tmp_path, {"start": "sleep 30", "smoke": "echo ok"}, ready_timeout=5, after_ready="exit 9")
    assert r["passed"] and r["after_ready"].strip() == ""
    assert "after_ready" not in phases.run_app(tmp_path, {"smoke": "echo ok"})
