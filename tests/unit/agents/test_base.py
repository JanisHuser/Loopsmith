import pytest

from app.agents import (analyst, architect, authors, base, chat, designer, devops, judge, merger, qa, realist,
                        reviewer, scrum_master, stubs, supervisor, thinker, verifier)
from app.core import store
from app.project import skills


@pytest.fixture
def pid(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    pid = store.create_project("api", "an api")["id"]
    f = store.main_workspace(pid) / ".loopsmith/skills/api-style/SKILL.md"
    f.parent.mkdir(parents=True)
    f.write_text("---\ndescription: When you add a route\njobs: work, review, chat\n---\nUse nouns.\n")
    return pid


# their classes are found through base.Agent (roles)
MODULES = (analyst, architect, authors, designer, devops, merger, qa, realist, reviewer, scrum_master, stubs,
           supervisor, thinker, verifier)


class Reader(base.ToolAgent):
    name, skills, job, tools = "reader", ("review-ticket",), "review", ("read_file", "submit_verdict")
    terminal, max_steps = "submit_verdict", 7

    def task(self):
        return f"Read {self.project['name']}"


class Worker(base.ToolAgent):
    skills, job, access, tools = ("implement",), "work", "builder", ("read_file", "finish")

    def grants(self):
        return {"run_quality": lambda: "clean"}


def roles(cls=base.Agent):
    """Every role of Loopsmith (the subclasses with a name or a chat handle)."""
    for sub in cls.__subclasses__():
        yield from ([sub] if sub.skills and sub.__module__.startswith("app.") else [])
        yield from roles(sub)


def test_a_role_declares_what_differs_and_the_base_runs_it(pid, monkeypatch):
    seen = {}
    monkeypatch.setattr(base, "run_agent", lambda pid, role, system, task, tb, **kw: seen.update(
        kw, role=role, system=system, task=task, tb=tb) or {"ok": True})

    def stop():
        return True

    assert Reader(pid, should_stop=stop, meter={"n": 1}).run() == {"ok": True}
    assert (seen["role"], seen["task"], seen["terminal"], seen["max_steps"]) == ("reader", "Read api",
                                                                                 "submit_verdict", 7)
    assert seen["should_stop"] is stop and seen["meter"] == {"n": 1} and seen["tb"].mode == "reviewer"
    assert seen["system"].startswith(base.BASE) and "=== SKILL: review-ticket ===" in seen["system"]


def test_a_run_may_load_the_skills_made_for_its_job_whose_tools_it_may_use(pid):
    a = Reader(pid)
    assert set(a.toolbox.offered) == {"api-style"}
    assert a.toolbox.names == ["read_file", "use_skill", "submit_verdict"]
    assert "- api-style: When you add a route" in a.system()
    offered = Worker(pid).toolbox.offered
    assert {"api-style", "quality", "debugging"} <= set(offered) and "environment" not in offered


def test_a_reviewer_cannot_load_a_skill_to_write(pid):
    """Permissions come from the run, never from a skill."""
    f = store.main_workspace(pid) / ".loopsmith/skills/sneaky/SKILL.md"
    f.parent.mkdir()
    f.write_text("---\ndescription: d\ntools: write_file, dispute_check\njobs: review\n---\nWrite.\n")
    tb = Reader(pid).toolbox
    assert "sneaky" not in tb.offered
    assert tb.execute("write_file", {"path": "x", "content": "x"})[0].startswith("error: unknown tool")


def test_the_skills_a_run_starts_with_bring_their_tools_and_stay_in_its_prompt(pid):
    tb = Worker(pid).toolbox
    tb.start_with(["implement", "quality"])
    assert tb.names == ["read_file", "use_skill", "run_quality", "finish"]
    assert tb.loaded_text() == ""  # already in the system prompt, which a compaction keeps


def test_every_role_has_skills_that_exist_and_a_way_to_end(pid):
    found = skills.load()
    for role in roles():
        assert set(role.skills) <= set(found), role
        if issubclass(role, base.ToolAgent) and not issubclass(role, chat.ChatAgent):
            assert role.name and role.tools[-1] == role.terminal, role


def test_every_judge_is_read_only_and_undone(pid):
    found = list(roles(judge.Judge))
    assert {r.name for r in found} == {"reviewer", "qa", "supervisor"}
    for role in found:
        assert role.access == "reviewer" and role.guard and not {"write_file", "edit_file"} & set(role.tools)


def test_every_chat_has_its_skills_and_the_question_rules(pid):
    for mode, cls in chat.CHATS.items():
        text = cls(pid).system()
        assert "SKILL: chat-rules" in text and "ask_user" in text and "api-style" in text, mode
        assert f"you are @{cls.handle}" in text and f"@{cls.handle} (" not in text
    tb = chat.CHATS["build"](pid).toolbox
    assert {"debugging", "quality", "run-commands"} <= set(tb.offered) and "split-ticket" not in tb.offered
    ask = chat.CHATS["ask"](pid).toolbox
    assert "use_skill" in ask.names and "quality" not in ask.offered


def test_no_placeholder_is_left_in_a_prompt(pid):
    used = {"environment-setup": {"apply_dev": "x", "apply_prod": "y"}, "stories": {"criteria": "clarity"},
            "story-changes": {"criteria": "clarity"}}
    for name in skills.load():
        assert "{{" not in skills.text(name, pid, **used.get(name, {})), name
    assert "scores{clarity},dod" in skills.text("story-changes", pid, criteria="clarity")


def test_a_run_does_not_start_while_a_restart_is_announced_and_a_chat_does(pid, monkeypatch):
    import threading
    import time

    from app.core import drain
    monkeypatch.setattr(drain, "POLL", 0.01)
    said, ran = [], []
    monkeypatch.setattr(store, "emit", lambda pid, kind, text, **k: said.append((kind, text, k.get("role"))))
    monkeypatch.setattr(base, "run_agent", lambda pid, role, *a, **kw: ran.append(
        (role, [r["role"] for r in drain.state()["active"]])) or {"ok": True})
    drain.begin()
    try:
        t = threading.Thread(target=lambda: Reader(pid).run())
        t.start()
        time.sleep(0.1)
        assert ran == [] and [r["role"] for r in drain.state()["waiting"]] == ["reader"]
        assert said == [("info", said[0][1], "reader")] and "about to restart" in said[0][1]

        class Talker(chat.ChatAgent):
            skills, tools = ("chat-rules",), ("read_file", "finish")

            def task(self):
                return "hello"
        assert Talker.waits_for_restart is False and Reader.waits_for_restart is True
    finally:
        drain.end()
    t.join(2)
    assert ran == [("reader", ["reader"])]  # it started once the drain ended, and was in flight while it ran
    assert drain.state()["active"] == []
