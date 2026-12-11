import pytest

from app.agents import devops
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


def test_without_ansible_the_playbook_is_kept_unchecked(tmp_path):
    hook = devops.write_playbook_hook(tmp_path, shell=lambda c, w, t: (127, "ansible-playbook: command not found"))
    assert "not syntax-checked" in hook("base", BOOK)


def test_the_tool_is_offered_and_a_refusal_is_not_terminal(tmp_path):
    tb = ToolBox(tmp_path, "builder", devops.TOOLS,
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

    monkeypatch.setattr(devops, "run_agent", agent)
    res, written = devops.fix_prod(p["id"], "FAIL at start: No module named uvicorn", lambda: "PASS: started")
    assert written == ["prod"] and res["result"] == "uvicorn was missing in prod"
    assert seen["profile"] == "prod" and seen["check"] == "PASS: started"
    assert "No module named uvicorn" in seen["task"] and "not run in prod" in seen["task"]
    assert "does not start in a FRESH prod sandbox" in seen["system"]  # the mock LLM matches on this
    assert "check_prod" in seen["tools"] and "write_file" not in seen["tools"]  # never project code


def test_fix_dev_works_in_the_dev_sandbox_and_writes_only_playbooks(tmp_path, monkeypatch):
    from app.core import store
    from app.workspace import sandbox
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("api", "an api")
    p["plan"] = {"stack": "py", "contract": "c", "test": {"command": "pytest -q tests"}}
    store.save(p)
    monkeypatch.setattr(devops, "run_shell", lambda cmd, cwd, timeout: (0, "ok"))
    seen = {}

    def agent(pid, role, system, task, tb, **kw):
        seen.update(profile=sandbox._profile.get(), task=task, system=system,
                    tools=[s["function"]["name"] for s in tb.schemas])
        tb.execute("write_playbook", {"kind": "dev", "content": "- hosts: localhost\n  connection: local\n"
                                                                "  tasks: [{pip: {name: [sqlalchemy]}}]\n"})
        return {"ok": True, "result": "sqlalchemy added to dev.yml"}

    monkeypatch.setattr(devops, "run_agent", agent)
    res, written = devops.fix_dev(p["id"], "tests: FAIL\nModuleNotFoundError: No module named 'sqlalchemy'")
    assert written == ["dev"] and res["result"] == "sqlalchemy added to dev.yml"
    assert seen["profile"] == "dev" and "No module named 'sqlalchemy'" in seen["task"]
    assert "a module they import is not installed" in seen["system"]  # the mock LLM matches on this
    assert "write_playbook" in seen["tools"] and "write_file" not in seen["tools"] and "edit_file" not in seen["tools"]
