import subprocess

from app.core import gitenv


def test_pin_adds_the_safe_values_once_and_keeps_what_is_set():
    env = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "user.name", "GIT_CONFIG_VALUE_0": "me"}
    gitenv.pin(env)
    gitenv.pin(env)
    assert env["GIT_CONFIG_COUNT"] == "3" and env["GIT_CONFIG_KEY_0"] == "user.name"
    assert {env[f"GIT_CONFIG_KEY_{i}"]: env[f"GIT_CONFIG_VALUE_{i}"] for i in (1, 2)} == gitenv.PINNED
    own = {"GIT_CONFIG_COUNT": "x"}
    gitenv.pin(own)
    assert own["GIT_CONFIG_COUNT"] == "2"


def test_git_in_the_engine_runs_neither_a_hook_nor_an_fsmonitor_of_the_workspace(tmp_path, monkeypatch):
    """An agent wrote .git/config and a pre-commit hook; the engine's next commit ran both, as the engine's user."""
    for k in ("GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0", "GIT_CONFIG_KEY_1", "GIT_CONFIG_VALUE_1"):
        monkeypatch.delenv(k, raising=False)

    def git(*args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=tmp_path,
                              capture_output=True, text=True)

    git("init", "-q")
    hook = tmp_path / ".git" / "hooks" / "pre-commit"
    hook.write_text(f"#!/bin/sh\ntouch {tmp_path}/hook-ran\n")
    hook.chmod(0o755)
    with (tmp_path / ".git" / "config").open("a") as f:
        f.write(f'[core]\n\tfsmonitor = "touch {tmp_path}/monitor-ran; false"\n')
    (tmp_path / "a.txt").write_text("a")
    git("add", "-A")
    git("commit", "-q", "-m", "one")
    assert (tmp_path / "hook-ran").exists()  # what git does by itself
    (tmp_path / "hook-ran").unlink()
    (tmp_path / "monitor-ran").unlink(missing_ok=True)

    gitenv.pin()  # the engine's own environment; monkeypatch puts back what was there
    (tmp_path / "b.txt").write_text("b")
    git("status")
    git("add", "-A")
    assert git("commit", "-q", "-m", "two").returncode == 0
    assert not (tmp_path / "hook-ran").exists() and not (tmp_path / "monitor-ran").exists()
