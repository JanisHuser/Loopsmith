from app.workspace import deps, phases, sandbox


def sandboxed(monkeypatch, ws):
    monkeypatch.setattr(sandbox, "enabled", lambda: True)
    monkeypatch.setattr(sandbox, "pid_for", lambda w: "p" if w == ws else "")


def test_the_dependency_files_in_install_order(tmp_path):
    for name in ("package.json", "requirements-dev.txt", "requirements.txt", "pyproject.toml", "go.mod", "notes.txt"):
        (tmp_path / name).write_text("x\n")
    assert deps.manifests(tmp_path) == ["requirements.txt", "requirements-dev.txt", "package.json", "go.mod"]


def test_a_pyproject_counts_only_when_it_declares_dependencies(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[tool.ruff]\nline-length = 120\n")
    assert deps.manifests(tmp_path) == []
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\ndependencies = ["sqlalchemy"]\n')
    assert deps.manifests(tmp_path) == ["pyproject.toml"]


def test_nothing_is_installed_outside_a_sandbox(tmp_path, monkeypatch):
    (tmp_path / "requirements.txt").write_text("sqlalchemy==2.0.30\n")
    monkeypatch.setattr(sandbox, "enabled", lambda: False)
    assert deps.command(tmp_path) == "" and deps.install(tmp_path) is None


def test_installed_once_per_sandbox_and_again_when_a_file_changes(tmp_path, monkeypatch):
    sandboxed(monkeypatch, tmp_path)
    (tmp_path / "requirements.txt").write_text("sqlalchemy==2.0.30\n")
    (tmp_path / "package.json").write_text("{}\n")
    first = deps.command(tmp_path)
    assert first.startswith("test -f /tmp/.loopsmith-deps-") and "pip install" in first
    assert "-r requirements.txt" in first
    assert "npm install" in first and deps.command(tmp_path) == first
    (tmp_path / "requirements.txt").write_text("sqlalchemy==2.0.30\npsycopg2-binary==2.9.9\n")
    assert deps.command(tmp_path) != first  # a new stamp: installed again


def test_a_failed_install_is_shown_to_the_worker_before_the_test_output(tmp_path, monkeypatch):
    sandboxed(monkeypatch, tmp_path)
    (tmp_path / "requirements.txt").write_text("sqlalchemy==9.9\n")
    ran = []

    def shell(cmd, cwd, timeout):
        ran.append(cmd)
        if cmd.startswith("test -f /tmp/.loopsmith-deps-"):
            return 1, ("ERROR: No matching distribution found for sqlalchemy==9.9\n"
                       "installing from requirements.txt failed")
        return 1, "E   ModuleNotFoundError: No module named 'sqlalchemy'\n"
    monkeypatch.setattr(deps, "run_shell", shell)
    monkeypatch.setattr(phases, "run_shell", shell)
    out = phases.run_tests(tmp_path, {"test": {"command": "pytest -q"}})["output"]
    assert out.startswith("dependencies: FAIL (installing from requirements.txt, exit 1)")
    assert "sqlalchemy==9.9" in out and "No module named 'sqlalchemy'" in out
    assert ran[0].startswith("test -f /tmp/.loopsmith-deps-")  # before the tests


def test_the_app_start_installs_them_too(tmp_path, monkeypatch):
    sandboxed(monkeypatch, tmp_path)
    (tmp_path / "requirements.txt").write_text("fastapi\n")
    sent = []
    monkeypatch.setattr(phases, "run_shell", lambda cmd, cwd, timeout: sent.append(cmd) or (1, ""))
    phases.run_app(tmp_path, {"start": "uvicorn app:app", "smoke": "true"}, setup="echo plan-setup")
    assert "loopsmith-deps-" in sent[0] and "plan-setup" in sent[0]


def test_the_packages_a_command_installs_by_name():
    assert deps.pip_packages("pip install 'httpx>=0.27' pytest-cov && pytest") == ["httpx", "pytest-cov"]
    assert deps.pip_packages("python3 -m pip install -q --target /x -r requirements.txt -e . ./lib Flask[async]") \
        == ["Flask"]
    uv = "uv pip install --index-url https://x/simple psycopg2-binary==2.9.9"
    assert deps.pip_packages(uv) == ["psycopg2-binary"]
    assert deps.pip_packages("npm install -g eslint; apt-get install -y jq") == []


def test_undeclared_packages_are_those_no_python_dependency_file_names(tmp_path):
    assert deps.undeclared(tmp_path, ["httpx"]) == ["httpx"]
    (tmp_path / "requirements-dev.txt").write_text("pytest\n")
    (tmp_path / "pyproject.toml").write_text('[project]\ndependencies = ["SQLAlchemy>=2", "psycopg2-binary"]\n')
    assert deps.undeclared(tmp_path, ["sqlalchemy", "psycopg2_binary", "pytest", "httpx", "httpx"]) == ["httpx"]
