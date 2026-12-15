"""@honeypot: the honeypot is tried exactly as an attack brings it up, and only what came up is saved."""
import subprocess
from contextlib import contextmanager

import pytest

from app.agents import chat, honeypot
from app.chat import sessions
from app.core import store
from app.loop import runner
from app.project import attack_plan, honeypot_setup, skills

WP = {"name": "WordPress 4.7", "setup": "apt-get install -y php", "start": "php -S 0.0.0.0:8080 -t wp",
      "ready": "curl -sf http://localhost:8080/"}


@pytest.fixture
def pid(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path)
    monkeypatch.setattr(honeypot.sandbox, "enabled", lambda: True)
    monkeypatch.setattr(runner, "is_running", lambda pid: False)
    return store.create_project("target", "")["id"]


@pytest.fixture
def lab(monkeypatch):
    """The arena: which targets were brought up, and why the next one fails ('' = it comes up)."""
    state = {"opened": [], "fails": "", "probed": []}

    class Lab:
        def probe(self, command):
            state["probed"].append(command)
            return "<title>WordPress 4.7</title>"

    @contextmanager
    def opened(p, target):
        state["opened"].append(target)
        if state["fails"]:
            raise honeypot.arena.Unavailable(state["fails"])
        yield Lab()
    monkeypatch.setattr(honeypot.arena, "opened", opened)
    return state


def tools(pid):
    return honeypot.tool_hooks(pid)


def test_it_is_a_chat_agent_with_its_skill_and_tools(pid):
    agent = chat.CHATS["honeypot"](pid)
    names = [s["function"]["name"] for s in agent.toolbox.schemas]
    assert {"show_honeypot", "try_honeypot", "save_honeypot", "run_command", "ask_user"} <= set(names)
    assert "honeypot" in sessions.MODES and "honeypot" not in sessions.READ_ONLY  # it waits while an attack runs
    assert skills.text("honeypot", pid).startswith("You set up the honeypot")
    assert chat.addressed("@honeypot set up WordPress") == "honeypot"


def test_a_trial_brings_the_honeypot_up_as_an_attack_does(pid, lab):
    out = tools(pid)["try_honeypot"](probe="curl -s localhost:8080", **WP)
    assert out.startswith("The honeypot came up") and "WordPress 4.7</title>" in out
    assert lab["opened"] == [WP] and lab["probed"] == ["curl -s localhost:8080"]
    lab["fails"] = "the setup command failed (exit 100): E: Unable to locate package php9"
    out = tools(pid)["try_honeypot"](**{**WP, "setup": "apt-get install -y php9"})
    assert out.startswith("error: the honeypot did not come up") and "php9" in out and "try_honeypot again" in out


def test_nothing_is_tried_without_a_sandbox_a_start_or_while_a_job_runs(pid, lab, monkeypatch):
    assert "start command" in tools(pid)["try_honeypot"](start=" ")
    monkeypatch.setattr(runner, "is_running", lambda pid: True)
    assert "job is running" in tools(pid)["try_honeypot"](**WP)
    monkeypatch.setattr(honeypot.sandbox, "enabled", lambda: False)
    assert "Settings → Sandbox" in tools(pid)["try_honeypot"](**WP)
    assert lab["opened"] == []


def test_only_commands_that_came_up_are_saved_with_the_chosen_methods(pid, lab):
    store.mutate(pid, lambda p: attack_plan.change(p, ["injection", "leaks"], {}))
    assert "have not come up" in tools(pid)["save_honeypot"](**WP)
    tools(pid)["try_honeypot"](**WP)
    assert "have not come up" in tools(pid)["save_honeypot"](**{**WP, "start": "php -S 0.0.0.0:9000"})
    assert tools(pid)["save_honeypot"](contract="admin may post", **WP).startswith("Saved")
    plan = attack_plan.of(store.load(pid))
    assert plan["methods"] == ["injection", "leaks"] and plan["target"] == {**WP, "contract": "admin may post"}
    assert "WordPress 4.7" in tools(pid)["show_honeypot"]()


def test_it_shows_an_empty_project_and_the_sandbox_state(pid, monkeypatch):
    out = tools(pid)["show_honeypot"]()
    assert "no code" in out and "SANDBOXES: on" in out and "project's own app" in out
    monkeypatch.setattr(honeypot.sandbox, "enabled", lambda: False)
    assert "OFF" in tools(pid)["show_honeypot"]()


def test_a_saved_honeypot_is_committed_to_the_repository(pid, lab):
    tools(pid)["try_honeypot"](**WP)
    assert ".loopsmith/honeypot/" in tools(pid)["save_honeypot"](contract="admin may post", **WP)
    ws = store.workspace(pid)
    assert honeypot_setup.read(ws) == {**WP, "contract": "admin may post"}
    log = subprocess.run(["git", "log", "-1", "--name-only", "--pretty=%s"], cwd=ws, capture_output=True, text=True)
    assert log.stdout.startswith("honeypot: WordPress 4.7") and ".loopsmith/honeypot/start.sh" in log.stdout
    assert subprocess.run(["git", "status", "--porcelain"], cwd=ws, capture_output=True, text=True).stdout == ""


def test_a_honeypot_only_in_the_repository_is_shown_as_not_in_use(pid):
    honeypot_setup.write(store.workspace(pid), {**WP, "contract": ""})
    assert "not in use: WordPress 4.7" in tools(pid)["show_honeypot"]()
