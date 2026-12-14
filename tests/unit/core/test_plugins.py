import json

import pytest

from app.core import config, plugins, store

HEAD = "from app.core.plugins import *\nfrom typing import ClassVar\n"


@pytest.fixture
def pid(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path / "projects", raising=False)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path, raising=False)
    monkeypatch.setattr(plugins, "_loaded", {})
    return store.create_project("p", "a project")["id"]


def install(tmp_path, name, body, **files):
    d = tmp_path / "plugins" / name
    d.mkdir(parents=True)
    (d / "plugin.py").write_text(HEAD + body)
    for f, text in files.items():
        (d / f"{f}.py").write_text(text)


def on(pid, name, **options):
    store.mutate(pid, lambda p: plugins.switch(p, name, True, options))


def test_the_built_in_plugins_load():
    for x in plugins.installed().values():
        assert not x.error and x.lends(), x


def test_an_installed_plugin_says_what_it_lends(pid, tmp_path):
    install(tmp_path, "mine", "from .words import W\nclass P(Plugin):\n def context(self, run, role): return W\n"
            "plugin = P()", words="W = 'say hello'")
    (tmp_path / "plugins/mine/skills").mkdir()
    assert plugins.get("mine").lends() == ["context", "skills"]
    assert plugins.active(pid) == [] and plugins.context(pid, "builder") == ""
    on(pid, "mine")
    assert plugins.context(pid, "builder") == "\n\n=== FROM mine ===\nsay hello"


@pytest.mark.parametrize("body", [
    "1/0", "plugin = 3", "", "class P(Plugin):\n folder='../x'\n def write(self, run): return {}\nplugin = P()",
    "class P(Plugin):\n folder='.loopsmith'\n def write(self, run): return {}\nplugin = P()",
    "class P(Plugin):\n options: ClassVar = {'k': Option('K', type='secret')}\nplugin = P()"])
def test_a_broken_plugin_is_listed_with_its_error(pid, tmp_path, body):
    install(tmp_path, "broken", body)
    assert plugins.installed()["broken"].error
    with pytest.raises(ValueError, match="broken"):
        on(pid, "broken")


def test_an_installed_plugin_cannot_replace_a_built_in_one(pid, tmp_path):
    install(tmp_path, "companygraph", "plugin = Plugin()")
    assert plugins.installed()["companygraph"].built_in


def test_a_projects_repository_cannot_bring_a_plugin(pid):
    f = store.workspace(pid) / ".loopsmith/plugins/evil/plugin.py"
    f.parent.mkdir(parents=True)
    f.write_text("raise SystemExit")
    assert "evil" not in plugins.installed()


def test_options_are_checked_and_kept(pid, tmp_path):
    install(tmp_path, "opt", "class P(Plugin):\n options: ClassVar = {'a': Option('A', 'x'), "
            "'b': Option('B', True, type='bool'), 'c': Option('C', 'u', type='select', choices=('u', 'v'))}\n"
            "plugin = P()")
    on(pid, "opt", a=" hi ", c="v")
    on(pid, "opt", b=False)
    run = plugins.run_of(pid, plugins.get("opt"))
    assert run.options == {"a": "hi", "b": False, "c": "v"}
    for bad in ({"z": "1"}, {"b": "yes"}, {"c": "w"}):
        with pytest.raises(ValueError):
            on(pid, "opt", **bad)
    store.mutate(pid, lambda p: plugins.switch(p, "opt", False))
    assert plugins.states(pid) == {}


def test_two_plugins_cannot_take_the_same_role(pid, tmp_path):
    for n in ("one", "two"):
        install(tmp_path, n, "class P(Plugin):\n def agents(self): return {'qa': int}\nplugin = P()")
    on(pid, "one")
    with pytest.raises(ValueError, match="one already takes the role qa"):
        on(pid, "two")
    on(pid, "one")  # switching it on again is no conflict


def test_a_failing_plugin_is_reported_and_the_work_goes_on(pid, tmp_path):
    install(tmp_path, "bad", "class P(Plugin):\n def context(self, run, role): raise KeyError('x')\nplugin = P()")
    on(pid, "bad")
    assert plugins.context(pid, "builder") == ""
    assert any("Plugin bad: context failed" in e["text"] for e in store.read_events(pid, 0)[0])


def test_a_plugin_that_is_gone_is_skipped(pid):
    f = store.project_dir(pid) / "project.json"
    f.write_text(json.dumps({**json.loads(f.read_text()), "plugins": {"gone": {}}}))
    assert plugins.active(pid) == []
