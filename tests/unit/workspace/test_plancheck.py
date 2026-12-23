from app.workspace import plancheck


def test_a_setup_command_is_run(tmp_path):
    assert plancheck.setup_error(tmp_path, "") == plancheck.setup_error(tmp_path, "true") == ""
    err = plancheck.setup_error(tmp_path, "echo no such package; exit 3")
    assert err.startswith("setup: FAIL") and "exit 3" in err and "no such package" in err


def test_a_setup_that_needs_the_project_itself_is_no_fault_before_the_project_is_written(tmp_path):
    says = "echo \"x does not appear to be a Python project: neither 'setup.py' nor 'pyproject.toml' found\"; exit 1"
    assert plancheck.setup_error(tmp_path, says, new=True) == ""
    assert "FAIL" in plancheck.setup_error(tmp_path, says)
    assert "FAIL" in plancheck.setup_error(tmp_path, "echo No matching distribution found for nope; exit 1", new=True)


def test_failing_tests_are_not_a_broken_test_command(tmp_path):
    def error(command):
        return plancheck.test_error(tmp_path, {"test": {"command": command}})
    assert error("") == error("true") == error("exit 1") == error("exit 4") == ""
    assert "command not found" in error("no-such-test-runner")
    assert "pytest does not accept it" in error("pytest() { return 4; }; pytest --nope")


def test_a_file_of_the_project_the_installer_cannot_read_is_named():
    assert plancheck.unreadable("This package has an invalid `build-system.requires` key in pyproject.toml.") \
        == "pyproject.toml"
    assert plancheck.unreadable("tomllib.TOMLDecodeError: Invalid statement (at line 3, column 1)") == "pyproject.toml"
    assert plancheck.unreadable("npm ERR! code EJSONPARSE") == "package.json"
    assert plancheck.unreadable("error in setup.py: bad version") == "setup.py"
    assert plancheck.unreadable("ERROR: No matching distribution found for nosuchpackage") == ""
    assert plancheck.unreadable("") == ""
