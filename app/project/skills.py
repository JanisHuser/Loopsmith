"""Skills: what an agent knows how to do, as text (no LLM). There is one base agent (app/agents/base.py); a skill
turns it into a builder, a reviewer, an environment fixer, ...

A skill is a folder with a SKILL.md: a frontmatter block, then the instructions. Frontmatter:
  name, description   the description is all an agent sees before it loads the skill: say WHEN to use it
  tools               tools the skill needs; loading it offers them, as far as the run permits them. A skill never
                      widens what a run may do: the run decides that (ToolBox mode, grants)
  jobs                the runs that may load it while they work: work, review, chat. Empty: only Loopsmith loads it
                      (it is the role of a run)

Built-in skills are in app/skills/<group>/<name>/SKILL.md, one group per role that uses them: builder, attacker,
devops, planner, product, reviewer, chat. The group only sorts them: a skill is known by its name alone, and names
are unique over all groups. A project adds its own, or replaces the text of a built-in one, with
.loopsmith/skills/<name>/SKILL.md in its repository; agents cannot write there.
"""
import re
from dataclasses import dataclass, replace
from pathlib import Path

from ..core import store

BUILT_IN = Path(__file__).resolve().parent.parent / "skills"
BUILT_IN_PATTERN = "*/*/SKILL.md"  # <group>/<name>/SKILL.md
JOBS = ("work", "review", "chat")
NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")
_FRONT = re.compile(r"\A---\n(.*?)\n---\n(.*)\Z", re.S)


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    body: str
    tools: tuple[str, ...] = ()
    jobs: tuple[str, ...] = ()


def _words(v: str) -> tuple[str, ...]:
    return tuple(x for x in re.split(r"[\s,]+", v) if x)


def parse(text: str, folder: str, default_jobs: tuple[str, ...] = ()) -> Skill | None:
    """The skill in a SKILL.md, None when it is not valid (no frontmatter, no description, a bad folder name)."""
    m = _FRONT.match(text.replace("\r\n", "\n"))
    if not m or not NAME.match(folder):
        return None
    pairs = (line.partition(":") for line in m.group(1).splitlines())
    front = {k.strip(): v.strip() for k, sep, v in pairs if sep}
    if not front.get("description") or not m.group(2).strip():
        return None
    jobs = tuple(j for j in _words(front["jobs"]) if j in JOBS) if "jobs" in front else default_jobs
    return Skill(folder, front["description"], m.group(2).strip(), _words(front.get("tools", "")), jobs)


def _folder(root: Path, default_jobs: tuple[str, ...] = (), pattern: str = "*/SKILL.md") -> dict[str, Skill]:
    out = {}
    for f in sorted(root.glob(pattern)):
        skill = parse(f.read_text(errors="replace"), f.parent.name, default_jobs)
        if skill:
            out[skill.name] = skill
    return out


def load(pid: str = "") -> dict[str, Skill]:
    """Every skill by name: the built-in ones, with the project's own on top. A project that replaces a built-in one
    changes its text only: its tools and who may load it stay."""
    out = _folder(BUILT_IN, pattern=BUILT_IN_PATTERN)
    if pid:
        for name, own in _folder(store.main_workspace(pid) / store.LS / "skills", ("work", "chat")).items():
            base = out.get(name)
            out[name] = replace(base, description=own.description, body=own.body) if base else own
    return out


def text(name: str, pid: str = "", **values: str) -> str:
    """The instructions of one skill; {{key}} in them becomes values[key]."""
    body = load(pid)[name].body
    for k, v in values.items():
        body = body.replace("{{" + k + "}}", v)
    return body
