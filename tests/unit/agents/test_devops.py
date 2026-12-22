import pytest

from app.agents import base, devops
from app.agents.tools import ToolBox

BOOK = "- hosts: localhost\n  connection: local\n  gather_facts: false\n  tasks: []\n"


def ok_shell(calls):
    def shell(cmd, cwd, timeout):
        calls.append((cmd, cwd))
        return 0, "playbook: ok"
    return shell


def test_writes_each_kind_after_a_syntax_check(tmp_path):
    calls, written = [], {}
    hook = devops.write_playbook_hook(tmp_path, written, shell=ok_shell(calls))
    for kind in devops.KINDS:
        assert hook(kind, BOOK).startswith(f"saved ansible/{kind}.yml")
    assert {k: p.read_text() for k, p in devops.playbook_paths(tmp_path).items()} == dict.fromkeys(devops.KINDS, BOOK)
    assert set(written) == set(devops.KINDS)
    assert calls[0] == ("ansible-playbook --syntax-check -i localhost, -c local ansible/base.yml", tmp_path)


def test_rejects_an_unknown_kind(tmp_path):
    hook = devops.write_playbook_hook(tmp_path, shell=ok_shell([]))
    assert hook("staging", BOOK).startswith("error: unknown playbook kind 'staging'")
    assert not (tmp_path / "ansible").exists()


def test_rejects_a_playbook_not_aimed_at_localhost(tmp_path):
    hook = devops.write_playbook_hook(tmp_path, shell=ok_shell([]))
    assert "connection: local" in hook("base", "- hosts: all\n  tasks: []\n")
    assert not devops.playbook_paths(tmp_path)["base"].exists()


def test_a_failing_syntax_check_is_refused_and_the_old_playbook_kept(tmp_path):
    hook = devops.write_playbook_hook(tmp_path, shell=ok_shell([]))
    hook("dev", BOOK)
    written = {}
    bad = devops.write_playbook_hook(tmp_path, written, shell=lambda c, w, t: (4, "ERROR! Syntax Error while loading"))
    out = bad("dev", BOOK + "  oops: [\n")
    assert out.startswith("error: ansible/dev.yml failed `ansible-playbook --syntax-check`")
    assert "Syntax Error" in out and not written
    assert devops.playbook_paths(tmp_path)["dev"].read_text() == BOOK
    assert bad("prod", BOOK).startswith("error:") and not devops.playbook_paths(tmp_path)["prod"].exists()


APT = BOOK.replace("tasks: []\n", "tasks:\n    - apt:\n        name: [python3-dev, firefox]\n")


def test_a_playbook_that_fails_when_it_runs_is_not_saved(tmp_path):
    """RecipeManager2's dev.yml was saved with `python3-distutils`, then with `firefox`: the sandbox made from it
    failed in the background both times, and the agent learned it by running the playbook by hand."""
    calls = []

    def shell(cmd, cwd, timeout):
        calls.append(cmd)
        if "--syntax-check" in cmd:
            return 0, "playbook: ok"
        if cmd.startswith("apt-cache search"):
            return 0, "firefox-esr\nfirefox-esr-l10n-de\n"
        failing = "firefox]" in (tmp_path / "ansible" / "dev.yml").read_text()
        return (2, "TASK [apt]\nfatal: [localhost]: FAILED! => {\"msg\": \"No package matching 'firefox' is "
                   "available\"}") if failing and "dev.yml" in cmd else (0, "ok=1")
    written: dict = {}
    hook = devops.write_playbook_hook(tmp_path, written, shell=shell)
    out = hook("dev", APT)
    assert out.startswith("error: not saved; ansible/dev.yml fails when it runs in the sandbox (exit 2), nothing is")
    assert "No package matching 'firefox'" in out and "names close to it: firefox-esr, firefox-esr-l10n-de" in out
    assert "add that source in a task before this one" in out  # a hint: the run alone decided
    assert "apt-cache policy" in out and not written and not devops.playbook_paths(tmp_path)["dev"].exists()
    assert calls[1] == devops.apply_command(["dev"]) and calls[2].startswith("apt-cache search --names-only -- firefox")
    good = APT.replace("firefox", "firefox-esr")
    assert hook("dev", good).startswith("saved ansible/dev.yml") and set(written) == {"dev"}
    out = hook("dev", APT)  # the one that ran stays when a later one fails
    assert "the playbook before it is kept" in out and devops.playbook_paths(tmp_path)["dev"].read_text() == good
    repo = "    - apt_repository:\n        repo: deb https://packages.example.org stable main\n"
    source = APT.replace("    - apt:", repo + "    - apt:").replace("firefox", "a-package-of-that-source")
    assert hook("dev", source).startswith("saved ansible/dev.yml")  # no name is read from the text: it ran through
    calls.clear()
    assert hook("prod", APT).startswith("saved ansible/prod.yml")  # prod has its own check, in a fresh prod sandbox
    assert calls == ["ansible-playbook --syntax-check -i localhost, -c local ansible/prod.yml"]


def test_without_ansible_the_playbook_is_kept_unchecked(tmp_path):
    hook = devops.write_playbook_hook(tmp_path, shell=lambda c, w, t: (127, "ansible-playbook: command not found"))
    assert "not syntax-checked" in hook("base", BOOK)


def test_the_tool_is_offered_and_a_refusal_is_not_terminal(tmp_path):
    tb = ToolBox(tmp_path, "builder", list(devops.EnvironmentSetup.tools),
                 hooks={"write_playbook": devops.write_playbook_hook(tmp_path, shell=ok_shell([]))})
    assert "write_playbook" in [s["function"]["name"] for s in tb.schemas]
    assert tb.execute("write_playbook", {"kind": "nope", "content": BOOK}) == (
        "error: unknown playbook kind 'nope'; use one of base, dev, prod", False)
    assert tb.execute("write_playbook", {"kind": "base", "content": BOOK})[0].startswith("saved")


def test_apply_command_runs_the_playbooks_in_order():
    assert devops.apply_command(["base", "dev"]) == (
        'ANSIBLE_NOCOLOR=1 ANSIBLE_PYTHON_INTERPRETER="$(command -v python3)" '
        "ansible-playbook -i localhost, -c local ansible/base.yml ansible/dev.yml")
    assert devops.apply_command(("base", "prod")).endswith("ansible/base.yml ansible/prod.yml")
    with pytest.raises(ValueError):
        devops.apply_command(["base", "qa"])
    with pytest.raises(ValueError):
        devops.apply_command([])


def test_fix_prod_works_in_the_prod_sandbox_with_check_prod_as_a_tool(tmp_path, monkeypatch):
    from app.core import store
    from app.workspace import sandbox
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("api", "an api")
    p["plan"] = {"stack": "py", "setup_command": "pip install fastapi uvicorn pytest", "contract": "c",
                 "run": {"start": "python -m uvicorn app.main:app --port 8001"}}
    store.save(p)
    monkeypatch.setattr(devops, "run_shell", lambda cmd, cwd, timeout: (0, "ok"))  # no ansible in unit tests
    seen = {}

    def agent(pid, role, system, task, tb, **kw):
        seen.update(profile=sandbox._profile.get(), task=task, system=system,
                    tools=[s["function"]["name"] for s in tb.schemas])
        seen["check"] = tb.execute("check_prod", {})[0]
        tb.execute("write_playbook", {"kind": "prod", "content": "- hosts: localhost\n  connection: local\n"
                                                                 "  tasks: [{pip: {name: [uvicorn]}}]\n"})
        return {"ok": True, "result": "uvicorn was missing in prod"}

    monkeypatch.setattr(base, "run_agent", agent)
    res, written = devops.ProdRepair(p["id"], "FAIL at start: No module named uvicorn", lambda: "PASS: started").work()
    assert written == ["prod"] and res["result"] == "uvicorn was missing in prod"
    assert seen["profile"] == "prod" and seen["check"] == "PASS: started"
    assert "No module named uvicorn" in seen["task"] and "not run in prod" in seen["task"]
    assert "does not start in a FRESH prod sandbox" in seen["system"]  # the mock LLM matches on this
    assert "check_prod" in seen["tools"] and "write_file" in seen["tools"]  # the dependency files, never code


def test_setup_is_told_what_is_broken_when_a_lane_waits_for_it(tmp_path, monkeypatch):
    from app.core import store
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("api", "an api")
    p["plan"] = {"stack": "py", "setup_command": "pip install -e .", "contract": "c"}
    store.save(p)
    why = "Root cause: dev.yml uses the npm module, sqlalchemy never installs"
    broken = devops.EnvironmentSetup(p["id"], why).task()
    assert "WHAT IS BROKEN" in broken and "npm module" in broken and "run_command" in broken
    assert "WHAT IS BROKEN" not in devops.EnvironmentSetup(p["id"]).task()


def test_a_playbook_sent_with_escaped_line_breaks_is_saved_as_meant(tmp_path):
    calls = []
    hook = devops.write_playbook_hook(tmp_path, {}, ok_shell(calls))
    sent = ("---\\n- hosts: localhost\\n  connection: local\\n  tasks:\\n    - pip:\n"
            "        requirements: requirements.txt")
    assert hook("dev", sent).startswith("saved ansible/dev.yml")
    text = (tmp_path / "ansible" / "dev.yml").read_text()
    assert "\\n" not in text and "  connection: local\n" in text


def test_a_shell_string_with_a_line_break_in_it_stays():
    book = BOOK + "    - shell: printf 'a\\nb' > /tmp/x\n"
    assert devops.unescape_lines(book) == book



def test_a_playbook_that_cannot_work_is_refused_with_what_to_write_instead(tmp_path):
    hook = devops.write_playbook_hook(tmp_path, {}, ok_shell([]))
    broken = BOOK + ("    - command: source /workspace/venv/bin/activate\n"
                     "    - command: git clone https://github.com/yourusername/recipe-manager.git /workspace/rm\n"
                     "    - command: cd /workspace/rm\n"
                     "    - npm:\n        path: /workspace\n")
    out = hook("base", broken)
    assert out.startswith("error: not saved") and not (tmp_path / "ansible" / "base.yml").exists()
    for hint in ("args: chdir:", "/workspace is the project already", "placeholder", "command: npm install"):
        assert hint in out
    fine = BOOK + ("    - command: npm install\n      args:\n        chdir: /workspace\n"
                   "    - shell: cd /workspace && make\n"
                   "    - file:\n        path: /workspace/data\n        state: directory\n"
                   "    - copy:\n        dest: /etc/app.conf\n        content: x\n")
    assert hook("base", fine).startswith("saved ansible/base.yml")


def test_a_file_task_with_content_is_refused():
    """TKT-11's leaf wrote package.json with the file module, which has no content parameter."""
    for task in ("    - name: Create package.json\n      file:\n        path: /workspace/package.json\n"
                 "        content: |\n          {}\n",
                 "    - ansible.builtin.file:\n        content: x\n        path: /a\n"):
        assert any("copy:" in why for why in devops.mistakes(BOOK + task)), task
    assert not devops.mistakes(BOOK + "    - file:\n        path: /a\n        state: touch\n"
                                      "      register: made\n    - copy:\n        content: x\n        dest: /b\n")


def test_devops_writes_the_dependency_files_and_no_project_code(tmp_path, monkeypatch):
    from app.core import store
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("shop", "x")
    tb = devops.ProdRepair(p["id"], "No module named psycopg2", lambda: "PASS").toolbox
    ok = tb.execute("write_file", {"path": "requirements.txt", "content": "psycopg2-binary==2.9.9\n"})[0]
    assert not ok.startswith("error:") and (store.workspace(p["id"]) / "requirements.txt").exists()
    refused = tb.execute("write_file", {"path": "app/main.py", "content": "x = 1\n"})[0]
    assert refused.startswith("error:") and "requirements.txt" in refused

