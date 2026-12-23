import os
import socket
import sys

import pytest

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


def test_a_failing_run_says_where_the_tests_belong_when_that_place_is_missing(tmp_path):
    cmd = "python3 -m pytest -q tests"
    told = phases.no_such_place(cmd, tmp_path)
    assert told.startswith("[The project's tests are run with `python3 -m pytest -q tests`, and there is no tests in")
    assert "write your tests as files in tests" in told
    (tmp_path / "tests.py").write_text("def test_x():\n    assert True\n")
    r = phases.run_tests(tmp_path, {"test": {"command": "echo pytest -q tests; exit 4"}}, target="tests.py")
    assert not r["passed"] and r["output"].startswith("[The project's tests are run with")
    (tmp_path / "tests").mkdir()
    assert phases.no_such_place(cmd, tmp_path) == "" and phases.no_such_place("npm test", tmp_path) == ""
    assert phases.no_such_place("pytest -q --maxfail=1 tests/test_a.py::test_b", tmp_path) != ""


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


def test_run_app_runs_the_setup_command_first(tmp_path):
    r = phases.run_app(tmp_path, {"start": "test -f installed && sleep 30", "ready": "true"}, ready_timeout=5,
                       setup="echo installing; touch installed")
    assert r["passed"], r
    assert "installing" not in r["log"]  # setup output only shows when setup fails


def test_run_app_stops_when_the_setup_command_fails(tmp_path):
    r = phases.run_app(tmp_path, {"start": "touch started; sleep 30"}, ready_timeout=5,
                       setup="echo 'No matching distribution'; exit 1")
    assert not r["passed"] and r["stage"] == "setup" and "setup command failed (exit 1)" in r["detail"]
    assert "No matching distribution" in r["log"] and not (tmp_path / "started").exists()


def test_run_app_names_failed_playbooks_when_the_app_does_not_run(tmp_path, monkeypatch):
    note = tmp_path / "provision-failed"
    note.write_text("the playbooks (base+prod) failed (exit 2):\nerror: externally-managed-environment\n")
    monkeypatch.setattr(phases, "PROVISION_NOTE", str(note))
    r = phases.run_app(tmp_path, {"start": "echo 'No module named uvicorn'; exit 1"}, ready_timeout=5)
    assert r["stage"] == "start" and "playbooks failed" in r["detail"]
    assert "No module named uvicorn" in r["log"] and "externally-managed-environment" in r["log"]
    ok = phases.run_app(tmp_path, {"smoke": "echo fine"})
    assert ok["passed"] and "playbooks" not in ok["detail"] + ok["log"]  # a run that passes is not blamed


def test_run_app_reports_not_ready(tmp_path):
    r = phases.run_app(tmp_path, {"start": "sleep 30", "ready": "false"}, ready_timeout=2)
    assert not r["passed"] and r["stage"] == "ready"


def test_ports_named_by_the_run_commands():
    assert phases.ports({"start": "uvicorn app:app --host 0.0.0.0 --port 8000",
                         "ready": "curl -sf http://localhost:8000/health", "smoke": "PORT=3000 npm start; "
                         "curl 127.0.0.1:5001/x"}) == [8000, 3000, 5001]
    assert phases.ports({"start": "python3 -m http.server -p 9000", "smoke": "ls"}) == [9000]
    assert phases.ports({"start": "./app"}) == []


def leftover_server(tmp_path, port):
    import subprocess
    return subprocess.Popen([PY, "-m", "http.server", str(port), "--bind", "127.0.0.1"], cwd=tmp_path,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def wait_open(port):
    import time
    for _ in range(50):
        if port_open(port):
            return
        time.sleep(0.1)
    raise AssertionError("server did not start")


def test_a_port_held_by_another_process_fails_at_stage_port(tmp_path):
    port = free_port()
    other = leftover_server(tmp_path, port)
    try:
        wait_open(port)
        r = phases.run_app(tmp_path, {"start": f"{PY} -m http.server --bind 127.0.0.1 {port}",
                                      "ready": f"curl -sf http://127.0.0.1:{port}/"}, ready_timeout=5,
                           free_ports=False)
        assert not r["passed"] and r["stage"] == "port"
        assert f"port {port} was already in use before the app started" in r["detail"]
        assert other.poll() is None  # outside the sandbox nothing is killed
    finally:
        other.kill()
        other.wait()


@pytest.mark.skipif(not os.path.exists("/proc/net/tcp"), reason="needs Linux /proc (the sandbox)")
def test_in_the_sandbox_a_leftover_server_is_stopped_first(tmp_path):
    port = free_port()
    other = leftover_server(tmp_path, port)
    try:
        wait_open(port)
        (tmp_path / "index.html").write_text("hi")
        r = phases.run_app(tmp_path, {"start": f"{PY} -m http.server --bind 127.0.0.1 {port}",
                                      "smoke": f"curl -sf http://127.0.0.1:{port}/index.html"}, ready_timeout=10,
                           free_ports=True)
        assert r["passed"], r
        assert r["freed_ports"] == [port] and other.wait(5) is not None
    finally:
        other.kill()
        other.wait()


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


def test_coverage_data_stays_out_of_the_workspace():
    cmd, _ = phases._coverage_wrap("pytest -q", "/tmp/x")
    assert cmd.startswith("COVERAGE_FILE=/tmp/x/.coverage pytest -q --cov=.")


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


def test_a_target_replaces_the_paths_the_test_command_ends_with(tmp_path):
    (tmp_path / "tests" / "unit").mkdir(parents=True)
    t = "tests/unit/test_x.py"
    assert phases.targeted("python3 -m pytest -q tests", t, tmp_path) == f"python3 -m pytest -q {t}"
    assert phases.targeted("pytest tests tests/unit", t, tmp_path) == f"pytest {t}"
    assert phases.targeted("npm test", t, tmp_path) == f"npm test {t}"  # no path to replace: appended
    assert phases.targeted("pytest -q --maxfail=1", t, tmp_path) == f"pytest -q --maxfail=1 {t}"
    assert phases.targeted("tests", t, tmp_path) == f"tests {t}"  # the command itself stays
    r = phases.run_tests(tmp_path, {"test": {"command": "echo ran"}}, target=t)
    assert r["command"] == f"echo ran {t}"


def test_packages_that_are_missing_but_not_the_projects_own_modules(tmp_path):
    (tmp_path / "app").mkdir()
    out = ("E   ModuleNotFoundError: No module named 'sqlalchemy'\n"
           "ERROR tests/unit/x.py - ModuleNotFoundError: No module named 'sqlalchemy'\n"
           "Error: Cannot find module 'express'\nError: Cannot find module './local'\n"
           "ModuleNotFoundError: No module named 'app.services.x'")
    assert phases.missing_modules(out, tmp_path) == ["sqlalchemy", "express"]
    assert phases.missing_modules("", tmp_path) == []


def test_a_planned_file_nobody_wrote_is_no_package(tmp_path):
    plan = {"structure": {"layout": ["calc.py", "src/app/main.py", "tests/"]}}
    out = "ModuleNotFoundError: No module named 'calc'\nModuleNotFoundError: No module named 'httpx'"
    assert phases.missing_modules(out, tmp_path, plan) == ["httpx"]
    assert phases.unwritten(out, tmp_path, plan) == ["calc.py"]
    (tmp_path / "calc.py").write_text("")
    assert phases.unwritten(out, tmp_path, plan) == []
    assert phases.unwritten("ModuleNotFoundError: No module named 'app.x'", tmp_path, plan) == ["src/app/main.py"]
    assert phases.unwritten(out, tmp_path, None) == []


def test_the_test_command_as_its_own_target_is_the_whole_suite(tmp_path):
    for target in ("", "echo -v", " echo -v ", "pytest"):
        assert phases.run_tests(tmp_path, {"test": {"command": "echo -v"}}, target=target)["command"] == "echo -v"


PYTEST_WITH_WARNINGS = """============================= FAILURES =============================
_____________________ test_directories_exist _____________________

    def test_directories_exist():
>       assert os.path.exists('docs')
E       AssertionError: assert False

tests/test_structure.py:8: AssertionError
=============================== warnings summary ===============================
""" + "".join(f"""src/models/m{i}.py:6
  /workspace/src/models/m{i}.py:6: MovedIn20Warning: The ``declarative_base()`` function is now available as
    Base = declarative_base()

""" for i in range(40)) + """-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
=========================== short test summary info ============================
FAILED tests/test_structure.py::test_directories_exist - AssertionError: assert False
================== 1 failed, 23 passed, 40 warnings in 2.10s ===================
"""


def test_a_failing_assertion_is_not_pushed_out_by_pytests_warnings():
    shown = phases.summary("tests", {"passed": False, "command": "pytest", "exit": 1, "output": PYTEST_WITH_WARNINGS})
    assert "assert os.path.exists('docs')" in shown and "MovedIn20Warning" not in shown
    assert "FAILED tests/test_structure.py::test_directories_exist" in shown
    assert "assert os.path.exists('docs')" not in PYTEST_WITH_WARNINGS[-2500:]  # as it was: cut off


NOT_IMPORTED = """/usr/local/lib/python3.12/site-packages/pytest_asyncio/plugin.py:306: PytestDeprecationWarning: The \
configuration option "asyncio_default_fixture_loop_scope" is unset.
The event loop scope for asynchronous fixtures will default to the fixture scope.

  warnings.warn(PytestDeprecationWarning(_DEFAULT_FIXTURE_LOOP_SCOPE_UNSET))
============================= test session starts ==============================
platform linux -- Python 3.12.16, pytest-8.3.2, pluggy-1.7.0 -- /usr/local/bin/python
cachedir: .pytest_cache
rootdir: /workspace
configfile: pyproject.toml
plugins: cov-5.0.0, asyncio-1.5.0, anyio-4.16.0
asyncio: mode=Mode.STRICT, debug=False, asyncio_default_fixture_loop_scope=None
collecting ... ERROR: found no collectors for /workspace/tests/test_importers.py::test_word_import_success

collected 0 items / 1 error

==================================== ERRORS ====================================
___________________ ERROR collecting tests/test_importers.py ___________________
/usr/local/lib/python3.12/site-packages/_pytest/python.py:493: in importtestmodule
    mod = import_path(
/usr/local/lib/python3.12/site-packages/_pytest/pathlib.py:582: in import_path
    importlib.import_module(module_name)
/usr/local/lib/python3.12/importlib/__init__.py:90: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
<frozen importlib._bootstrap>:1387: in _gcd_import
    ???
<frozen importlib._bootstrap>:935: in _load_unlocked
    ???
/usr/local/lib/python3.12/site-packages/_pytest/assertion/rewrite.py:339: in _rewrite_test
    tree = ast.parse(source, filename=strfn)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
/usr/local/lib/python3.12/ast.py:52: in parse
    return compile(source, filename, mode, flags,
E     File "/workspace/tests/test_importers.py", line 75
E       mock_file_content = b\"\"\"
E                           ^
E   SyntaxError: unterminated triple-quoted string literal (detected at line 130)
=========================== short test summary info ============================
ERROR tests/test_importers.py
=============================== 1 error in 0.05s ===============================
"""


def test_a_test_file_that_does_not_import_shows_its_error_not_pytests_own_frames():
    """What the recipe manager's 8B worker got 14 times in a row: the SyntaxError of its own test file came last,
    after a plugin's warning, the session's header and ten frames of pytest and importlib."""
    shown = phases.digest(NOT_IMPORTED, 2500)
    assert "SyntaxError: unterminated triple-quoted string literal" in shown
    assert 'File "/workspace/tests/test_importers.py", line 75' in shown
    assert "ERROR collecting tests/test_importers.py" in shown and "1 error in" in shown
    for noise in ("PytestDeprecationWarning", "platform linux", "plugins:", "rootdir:", "_pytest/python.py",
                  "frozen importlib", "importlib/__init__.py", "ast.py:52", "^^^^"):
        assert noise not in shown
    assert len(shown) < 800


def test_the_projects_own_frames_and_an_error_before_the_session_stay():
    out = ("============================= test session starts ==============================\n"
           "rootdir: /workspace\ncollected 1 item\n\n"
           "=================================== FAILURES ===================================\n"
           "____ test_x ____\nsrc/app/service.py:12: in load\n    return parse(raw)\n"
           "src/app/parse.py:4: in parse\n    raise ValueError(raw)\nE   ValueError: bad\n"
           "=========================== 1 failed in 0.01s ===========================\n")
    shown = phases.quiet(out)
    assert "src/app/service.py:12: in load\n    return parse(raw)" in shown and "rootdir" not in shown
    crashed = "Traceback (most recent call last):\nModuleNotFoundError: No module named 'pytest'\n"
    assert phases.quiet(crashed) == crashed  # no session: nothing of it is a header
    before = "ImportError: cannot import conftest\nUserWarning: old\n" + out
    assert phases.quiet(before).startswith("ImportError: cannot import conftest")  # an error up front is kept


def test_output_without_a_warnings_summary_stays_as_it_is():
    out = "E   assert 1 == 2\n=== short test summary info ===\nFAILED t.py::x\n"
    assert phases.without_warnings(out) == out


def _pytest_run(failures, errors=(), passed=3):
    """pytest output with long tracebacks: `failures` are (test name, assertion line)."""
    trace = "".join(f"\nsrc/deep/mod{i}.py:{i}: in call_{i}\n    return call_{i + 1}(x)" for i in range(40))
    out = "========================= test session starts ==========================\n"
    if errors:
        out += "================================ ERRORS ================================\n"
        for path, msg in errors:
            out += f"_______________ ERROR collecting {path} _______________\n{trace}\nE   {msg}\n"
    if failures:
        out += "=============================== FAILURES ===============================\n"
        for name, line in failures:
            out += (f"______________________________ {name} ______________________________\n\n"
                    f"    def {name}():\n{trace}\n>       {line}\nE       AssertionError: assert False\n\n"
                    "tests/test_x.py:8: AssertionError\n")
    out += "=========================== short test summary info ============================\n"
    out += "".join(f"FAILED tests/test_x.py::{name} - AssertionError: assert False\n" for name, _ in failures)
    out += "".join(f"ERROR {path}\n" for path, _ in errors)
    return out + f"============== {len(failures)} failed, {passed} passed in 1.00s ==============\n"


def test_long_tracebacks_are_shortened_to_what_failed_and_why():
    out = _pytest_run([("test_directories_exist", "assert os.path.exists('docs')"),
                       ("test_totals", "assert total(cart) == 12")])
    shown = phases.digest(out, 2500)
    assert len(shown) <= 2500 < len(out)
    assert "___ test_directories_exist ___" in shown and ">       assert os.path.exists('docs')" in shown
    assert ">       assert total(cart) == 12" in shown and "tests/test_x.py:8: AssertionError" in shown
    assert "FAILED tests/test_x.py::test_totals" in shown and "2 failed, 3 passed" in shown
    assert "assert os.path.exists('docs')" not in out[-2500:]  # the plain tail, as it was


def test_a_collection_error_keeps_its_cause():
    out = _pytest_run([], errors=[("tests/test_db.py", "ModuleNotFoundError: No module named 'sqlalchemy'")])
    assert "E   ModuleNotFoundError: No module named 'sqlalchemy'" in phases.digest(out, 1500)


def test_more_failures_than_fit_are_counted_and_the_totals_kept():
    out = _pytest_run([(f"test_case_{i}", f"assert f({i}) == {i}") for i in range(30)])
    shown = phases.digest(out, 1500)
    assert len(shown) <= 1500 and ">       assert f(0) == 0" in shown
    assert "[25 more failing tests left out]" in shown and "30 failed, 3 passed" in shown
    assert "FAILED tests/test_x.py::test_case_0" in shown and "more lines ...]" in shown


def test_output_that_is_not_pytest_keeps_its_start_and_its_end():
    out = "not ok 1 - REQ-1.1 setup\n" + "noise\n" * 2000 + "# failed 1 of 3\n"
    shown = phases.digest(out, 1500)
    assert len(shown) <= 1500 and shown.startswith("not ok 1 - REQ-1.1") and shown.endswith("# failed 1 of 3\n")
    assert "characters left out" in shown
