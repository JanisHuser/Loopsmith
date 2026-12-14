"""Plugins: parts of Loopsmith that come from somewhere else (no LLM). Loopsmith is the core: it orders the work, keeps
the project and checks the results. A plugin may lend it

  agents    another agent for a role (a subclass of the built-in one, so the loop gets the result it expects)
  skills    a skills/ folder: new skills, or other instructions for a built-in one (app/project/skills.py)
  context   what agents read besides their task: rules, decisions, a vocabulary (their input)
  source    requirements, user stories and tickets from another system (app/loop/exchange.py saves them)
  sink      files about the project for another system, written whenever work is delivered (its output)

A plugin only returns data; the core checks and saves it. It is a folder with a plugin.py that sets `plugin` to an
instance of a Plugin subclass: built-in ones in app/plugins/, installed ones in <data>/plugins/. Its Python runs inside
Loopsmith with all its rights, so plugins are never loaded from a project's repository, which agents write to.
A project uses the plugins switched on for it: p["plugins"] = {name: {"options": {...}, "written": [...]}}.
"""
import importlib.util
import json
import re
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, TypeVar

from . import config, store

BUILT_IN = Path(__file__).resolve().parent.parent / "plugins"
NAME = re.compile(r"^[a-z][a-z0-9_]{0,40}$")
OPTION_TYPES = ("str", "text", "bool", "select")  # no secrets: options are stored with the project
CONTEXT_LIMIT = 8000  # characters one plugin may add to a system prompt
T = TypeVar("T")


@dataclass(frozen=True)
class Option:
    label: str
    default: Any = ""
    help: str = ""
    type: str = "str"
    choices: tuple[str, ...] = ()


@dataclass(frozen=True)
class Run:
    """What a plugin gets to work with. `project` is a copy: changing it changes nothing."""
    project: dict
    options: dict[str, Any]
    workspace: Path
    commit: str = ""  # the commit the workspace is at
    published: bool = False  # that commit reaches the project's remote with this delivery


@dataclass
class Requirement:
    """key: its id in the other system; importing it again updates the same requirement."""
    key: str
    title: str
    acceptance_criteria: list[str]
    description: str = ""
    priority: str = "must"  # must | should | could
    kind: str = "functional"  # functional | non_functional


@dataclass
class Story:
    key: str
    title: str
    as_a: str = ""
    i_want: str = ""
    so_that: str = ""
    requirements: list[str] = field(default_factory=list)  # keys of requirements
    edge_cases: list[str] = field(default_factory=list)
    depends_on: list[str] = field(default_factory=list)  # keys of stories
    description: str = ""


@dataclass
class Ticket:
    key: str
    title: str
    description: str = ""
    acceptance: list[str] = field(default_factory=list)
    type: str = "task"  # story | task | chore | bug
    priority: str = "B"  # A | B | C
    requirements: list[str] = field(default_factory=list)  # keys of requirements
    depends_on: list[str] = field(default_factory=list)  # keys of tickets


@dataclass
class Import:
    """What a source gives. notes: what it could not translate, for the user to read."""
    requirements: list[Requirement] = field(default_factory=list)
    stories: list[Story] = field(default_factory=list)
    tickets: list[Ticket] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


class Plugin:
    """The base of every plugin. Override only what the plugin lends; the core offers just that."""
    title: ClassVar[str] = ""
    description: ClassVar[str] = ""
    options: ClassVar[dict[str, Option]] = {}
    folder: ClassVar[str] = ""  # where its files go, e.g. "docs/companygraph"; the folder is the plugin's own

    def agents(self) -> dict[str, type]:
        """role (app/agents/roles.py) -> the class that takes it."""
        return {}

    def context(self, run: Run, role: str) -> str:
        """Text for an agent of `role`, '' for none."""
        return ""

    def read(self, run: Run) -> Import:
        """The source: what the other system holds now."""
        raise NotImplementedError

    def write(self, run: Run) -> dict[str, str]:
        """The sink: path within `folder` -> content. A file it wrote before and leaves out is removed."""
        raise NotImplementedError


@dataclass
class Loaded:
    name: str
    path: Path
    built_in: bool
    plugin: Plugin | None = None
    error: str = ""

    def lends(self) -> list[str]:
        """What it offers, for the Plugins page."""
        if self.plugin is None:
            return []
        cls = type(self.plugin)
        own = [k for k in ("agents", "context") if getattr(cls, k) is not getattr(Plugin, k)]
        own += ["source"] if cls.read is not Plugin.read else []
        own += ["sink"] if cls.write is not Plugin.write else []
        return own + (["skills"] if (self.path / "skills").is_dir() else [])


_loaded: dict[Path, Loaded] = {}
_lock = threading.RLock()


def _check(plugin: object) -> Plugin:
    if not isinstance(plugin, Plugin):
        raise TypeError("plugin.py must set `plugin` to an instance of a Plugin subclass")
    if type(plugin).write is not Plugin.write:
        parts = Path(plugin.folder).parts
        if not parts or Path(plugin.folder).is_absolute() or any(x.startswith(".") for x in parts):
            raise ValueError(f"folder {plugin.folder!r} must be a visible folder inside the project")
    for key, o in plugin.options.items():
        if o.type not in OPTION_TYPES or (o.type == "select" and o.default not in o.choices):
            raise ValueError(f"option {key}: type {o.type!r} or its default is not valid")
    return plugin


def _load(path: Path, built_in: bool) -> Loaded:
    """Import one plugin, once per process. A broken one is listed with its error and never stops Loopsmith."""
    with _lock:
        if path in _loaded:
            return _loaded[path]
        out = Loaded(path.name, path, built_in)
        module = f"loopsmith_plugin_{path.name}"
        try:
            spec = importlib.util.spec_from_file_location(module, path / "plugin.py",
                                                          submodule_search_locations=[str(path)])
            if spec is None or spec.loader is None:
                raise ImportError("plugin.py cannot be imported")
            m = importlib.util.module_from_spec(spec)
            sys.modules[module] = m  # its relative imports need it
            spec.loader.exec_module(m)
            out.plugin = _check(getattr(m, "plugin", None))
        except Exception as e:  # whatever someone else's code raises
            sys.modules.pop(module, None)
            out.error = f"{type(e).__name__}: {e}"
        _loaded[path] = out
        return out


def installed() -> dict[str, Loaded]:
    """Every plugin by name. An installed one cannot take the name of a built-in one."""
    out: dict[str, Loaded] = {}
    for root, built_in in ((BUILT_IN, True), (config.DATA_DIR / "plugins", False)):
        for f in sorted(root.glob("*/plugin.py")):
            if NAME.match(f.parent.name) and f.parent.name not in out:
                out[f.parent.name] = _load(f.parent, built_in)
    return out


def get(name: str) -> Loaded:
    x = installed().get(name)
    if x is None or x.plugin is None:
        raise ValueError(f"plugin {name}: {x.error if x else 'not installed'}")
    return x


def states(pid: str) -> dict[str, dict]:
    """The project's plugin settings, read without migrating the project ({} when there is no such project)."""
    try:
        out: dict[str, dict] = json.loads((store.project_dir(pid) / "project.json").read_text()).get("plugins") or {}
        return out
    except (OSError, ValueError):
        return {}


def active(pid: str) -> list[Loaded]:
    """The plugins switched on for the project, in the order they were; broken or removed ones are left out."""
    on = states(pid) if pid else {}
    every = installed() if on else {}
    return [every[n] for n in on if n in every and every[n].plugin is not None]


def options(plugin: Plugin, saved: dict) -> dict[str, Any]:
    return {k: saved.get(k, o.default) for k, o in plugin.options.items()}


def check_options(plugin: Plugin, given: dict) -> dict[str, Any]:
    """The options to save; unknown ones and values of the wrong kind are refused."""
    out: dict[str, Any] = {}
    for k, v in given.items():
        o = plugin.options.get(k)
        if o is None:
            raise ValueError(f"unknown option {k}")
        if not isinstance(v, bool if o.type == "bool" else str):
            raise ValueError(f"{o.label}: expected {'yes or no' if o.type == 'bool' else 'text'}")
        if o.type == "select" and v not in o.choices:
            raise ValueError(f"{o.label}: must be one of {', '.join(o.choices)}")
        out[k] = v.strip() if isinstance(v, str) and o.type != "text" else v
    return out


def switch(p: dict, name: str, on: bool, given: dict | None = None) -> None:
    """Switch a plugin on (with options) or off for the project `p`. Two plugins cannot take the same role."""
    mine: dict[str, dict] = p.setdefault("plugins", {})
    if not on:
        mine.pop(name, None)  # also one that is broken or gone
        return
    plugin = get(name).plugin
    assert plugin is not None
    roles = set(plugin.agents())
    for other in mine:
        x = installed().get(other)
        both = roles & set(x.plugin.agents()) if x and x.plugin and other != name else set()
        if both:
            raise ValueError(f"{other} already takes the role {', '.join(sorted(both))}: switch it off first")
    state = mine.setdefault(name, {})
    state["options"] = {**(state.get("options") or {}), **check_options(plugin, given or {})}


def attempt(pid: str, name: str, what: str, fn: Callable[[], T], default: T) -> T:
    """Run a plugin's code during the loop: when it fails the user is told and the work goes on without it."""
    try:
        return fn()
    except Exception as e:  # whatever someone else's code raises
        store.emit(pid, "warn", f"Plugin {name}: {what} failed: {type(e).__name__}: {e}")
        return default


def run_of(pid: str, x: Loaded, commit: str = "", published: bool = False) -> Run:
    assert x.plugin is not None
    p = store.load(pid)
    saved = ((p.get("plugins") or {}).get(x.name) or {}).get("options") or {}
    return Run(p, options(x.plugin, saved), store.workspace(pid), commit, published)


def context(pid: str, role: str) -> str:
    """What the project's plugins tell an agent of `role`, for its system prompt; '' for nothing."""
    out = ""
    for x in active(pid):
        plugin = x.plugin
        if plugin is None or type(plugin).context is Plugin.context:
            continue

        def ask(x: Loaded = x, plugin: Plugin = plugin) -> str:
            return str(plugin.context(run_of(pid, x), role) or "")
        text = attempt(pid, x.name, "context", ask, "").strip()
        if text:
            out += f"\n\n=== FROM {plugin.title or x.name} ===\n{text[:CONTEXT_LIMIT]}"
    return out
