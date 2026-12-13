from app.workspace import plancheck


def test_a_setup_command_is_run(tmp_path):
    assert plancheck.setup_error(tmp_path, "") == plancheck.setup_error(tmp_path, "true") == ""
    err = plancheck.setup_error(tmp_path, "echo no such package; exit 3")
    assert err.startswith("setup: FAIL") and "exit 3" in err and "no such package" in err


def test_failing_tests_are_not_a_broken_test_command(tmp_path):
    def error(command):
        return plancheck.test_error(tmp_path, {"test": {"command": command}})
    assert error("") == error("true") == error("exit 1") == error("exit 4") == ""
    assert "command not found" in error("no-such-test-runner")
    assert "pytest does not accept it" in error("pytest() { return 4; }; pytest --nope")
