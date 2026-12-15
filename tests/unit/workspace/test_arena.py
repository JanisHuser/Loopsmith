"""The arena with a scripted app and no Docker: what counts as an exploit, and that nothing runs without a sandbox."""
from contextlib import nullcontext

import pytest

from app.core import config, store
from app.workspace import arena, sandbox

OK = {"passed": True, "stage": "ok", "detail": "fine", "output": "pwned", "log": ""}


def failed(stage, exit_code=1):
    return {"passed": False, "stage": stage, "detail": f"smoke command failed (exit {exit_code})", "output": "",
            "log": ""}


@pytest.fixture
def shells(monkeypatch):
    """Commands run in the arena; `control` is the exit code of a script without the app."""
    state = {"cmds": [], "control": 1, "app": OK}

    def run_shell(cmd, ws, timeout):
        state["cmds"].append(cmd)
        return (state["control"] if f"timeout {arena.CONTROL_TIMEOUT}" in cmd else 0), ""
    monkeypatch.setattr(arena, "run_shell", run_shell)
    monkeypatch.setattr(arena.phases, "run_app", lambda ws, run, *a: state["app"])
    return state


def test_an_exploit_works_only_when_it_fails_without_the_app(shells, tmp_path):
    a = arena.Arena(tmp_path, {"start": "serve", "ready": ""}, 5)
    assert a.fire("attack").worked
    assert shells["cmds"][0] == arena.RESTORE  # every attack starts from the installed state
    shells["control"] = 0
    shot = a.fire("exit 0")
    assert not shot.worked and "without the app" in shot.why


def test_a_command_line_tool_is_controlled_in_an_empty_folder(shells, tmp_path):
    arena.Arena(tmp_path, {"start": "", "ready": ""}, 5).fire("python3 calc.py")
    assert shells["cmds"][-1].startswith('cd "$(mktemp -d)"')


def test_a_script_that_hangs_is_told_apart_and_an_app_that_does_not_start_proves_nothing(shells, tmp_path):
    a = arena.Arena(tmp_path, {"start": "serve", "ready": ""}, 5)
    shells["app"] = failed("smoke")
    assert not a.fire("x").worked and not a.fire("x").hung
    shells["app"] = failed("smoke", 124)
    assert a.fire("x").hung
    shells["app"] = failed("start")
    with pytest.raises(arena.Unavailable):
        a.fire("x")


def test_without_sandboxes_nothing_is_attacked(shells):
    with pytest.raises(arena.Unavailable, match="sandboxes are off"), arena.opened("any"):
        pytest.fail("must not open")
    assert shells["cmds"] == []


def test_opened_cuts_the_network_after_setup_and_before_anything_runs(shells, monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    p = store.create_project("api", "x")
    p["plan"] = {"setup_command": "pip install x", "run": {"start": "serve"}, "contract": ""}
    store.save(p)
    (store.workspace(p["id"]) / "app.py").write_text("x")
    store.git_commit(p["id"], "code")
    monkeypatch.setattr(sandbox, "enabled", lambda: True)
    monkeypatch.setattr(sandbox, "reset", lambda *a, **k: shells["cmds"].append("RESET"))
    monkeypatch.setattr(sandbox, "cut_off", lambda pid, box, prof: shells["cmds"].append(f"CUT {box}"))
    monkeypatch.setattr(arena.leases, "hold", lambda *a: nullcontext())
    with arena.opened(p["id"]) as a:
        assert a.ws != store.workspace(p["id"]) and (a.ws / "app.py").exists()
        assert len(a.secret) == 256 and a.run["start"] == f"export HONEYTOKEN={a.secret}; serve"
        assert sandbox.key_for(a.ws) == (p["id"], "attack")
    assert shells["cmds"][:4] == ["RESET", "pip install x", "CUT attack", arena.SAVE]
    assert shells["cmds"][-1] == "RESET" and not a.ws.exists()
    assert (store.workspace(p["id"]) / "app.py").exists()


def test_the_honeytoken_is_proven_only_when_the_app_reveals_it(shells, tmp_path):
    a = arena.Arena(tmp_path, {"start": "serve", "ready": ""}, 5, secret="CANARY-TOKEN")
    shells["app"] = {**OK, "output": "the app leaked CANARY-TOKEN"}
    assert a.fire("x").canary  # the live token is in the output
    shells["app"] = OK
    assert not a.fire("x").canary


def test_a_probe_shows_what_answers_and_judges_nothing(shells, tmp_path):
    a = arena.Arena(tmp_path, {"start": "serve", "ready": ""}, 5)
    shells["app"] = failed("smoke")
    assert "pwned" not in a.probe("curl -s localhost") and "smoke command failed" in a.probe("curl -s localhost")
    shells["app"] = {**OK, "output": "<h1>WordPress 4.7</h1>", "log": "listening"}
    seen = a.probe("curl -s localhost")
    assert "WordPress 4.7" in seen and "[app log]\nlistening" in seen and shells["cmds"][-1] == arena.RESTORE
