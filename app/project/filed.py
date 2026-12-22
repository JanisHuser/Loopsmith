"""Requirement files as what the loop builds (no LLM). The files are the source (docs/requirements/, format in
requirement_files.py); the project's data follows them every time the loop looks (sync):

  a requirement file of an agreed story   -> a requirement of the project (p["requirements"]), with the `file` it
                                             comes from: its sentence is the description, its examples are the
                                             acceptance criteria, a test checks it
  an agreed story (a folder)              -> a user story (p["stories"], with its `folder`) and, once there is a plan,
                                             a feature of its own: a story is what gets delivered

A story is agreed when every requirement in it is agreed or done and its files keep the format; a draft is not built
from. Stories become features in the order they were agreed (p["agreed"]: when each requirement was), two agreed in
one step by folder name. A requirement whose sentence or examples changed is a new requirement to the loop: its
check and verdict are gone, its story is designed again. One that is a draft again, or whose file is gone, is no
longer a requirement: its check counts in no gate.

The loop keeps its handles (REQ-7, US-3, F4): they are how tickets, checks and criteria name a requirement. The path
stays the identity: a handle belongs to its file for as long as the file is there.
"""
import re
import time
from pathlib import Path

from ..domain import criteria
from . import requirement_files, stories
from .feature_plan import FINISHED

FILE, FOLDER = "file", "folder"
SAID = ("description", "acceptance_criteria")


def _agreed(story: dict) -> bool:
    reqs = story["requirements"]
    return bool(story["has_story"] and reqs and requirement_files.status(story) in ("agreed", "done")
                and all(r["sound"] for r in reqs))


def agreed(root: Path, folder: str) -> bool:
    """Whether the user still agrees the whole story."""
    return any(s["name"] == folder and _agreed(s) for s in requirement_files.read(root))


def agreed_stories(p: dict, root: Path, now: float | None = None) -> list[dict]:
    """The stories that are built, in the order they were agreed. Stamps the requirements agreed since the last look
    (a file agreed by hand has no time yet) and forgets the ones that are no longer agreed."""
    live = [s for s in requirement_files.read(root) if _agreed(s)]
    names = {r["name"] for s in live for r in s["requirements"]}
    stamps = p.setdefault("agreed", {})
    for name in sorted(names):
        stamps.setdefault(name, now or time.time())
    for name in [n for n in stamps if n not in names]:
        del stamps[name]
    return sorted(live, key=lambda s: (max(stamps[r["name"]] for r in s["requirements"]), s["name"]))


def waiting(root: Path) -> list[str]:
    """The stories nothing is built from yet, each with why: what the user would agree, or what breaks the format."""
    out = []
    for s in requirement_files.read(root):
        drafts = [r["name"].split("/")[1] for r in s["requirements"] if r["status"] == "draft"]
        broken = [r["name"].split("/")[1] for r in s["requirements"] if not r["sound"]]
        if not s["has_story"]:
            out.append(f"{s['name']}: no story.md")
        elif broken:
            out.append(f"{s['name']}: {', '.join(broken)} break(s) the format")
        elif drafts:
            out.append(f"{s['name']}: {len(drafts)} draft(s) to agree")
        elif not s["requirements"]:
            out.append(f"{s['name']}: no requirement yet")
    return out


def _last(p: dict) -> int:
    """The highest number a requirement's handle ever had: a handle is never given twice, whatever was removed."""
    return max([int(p.get("req_next") or 0),
                *(int(r["id"].split("-")[1]) for r in p["requirements"] if re.fullmatch(r"REQ-\d+", str(r.get("id"))))])


def _fresh(name: str, handle: str, said: dict, prev: dict | None) -> dict:
    """A requirement without check or verdict: it is verified from scratch. prev: what it was before, so its unchanged
    examples keep their ids. verification: "automated" (a test checks it) until the Verifier found that none can."""
    return criteria.stamp({"id": handle, FILE: name, **said, "verification": "automated", "check": None,
                           "result": None, "passed_review": False, "fail_streak": 0}, prev)


def _requirements(p: dict, live: list[dict], report: dict) -> dict[str, str]:
    """p["requirements"] follows the files. Returns the handle of every requirement file that is built."""
    by_file = {r.get(FILE) or r["id"]: r for r in p["requirements"]}  # one of an older Loopsmith has no file
    n = _last(p)
    out: list[dict] = []
    handles = {}
    for story in live:
        for q in story["requirements"]:
            said = {"title": q["title"], "description": q["sentence"], "acceptance_criteria": q["examples"]}
            prev = by_file.get(q["name"])
            if prev and all(prev.get(k) == said[k] for k in SAID):
                rec = {**prev, "title": said["title"]}
            else:
                if not prev:
                    n += 1
                report["changed" if prev else "added"].append(q["name"])
                rec = _fresh(q["name"], prev["id"] if prev else f"REQ-{n}", said, prev)
            handles[q["name"]] = rec["id"]
            out.append(rec)
    report["removed"] += sorted(f for f in by_file if f not in handles)
    p["requirements"] = out
    p["req_next"] = n
    return handles


def _stories(p: dict, live: list[dict], handles: dict[str, str]) -> dict[str, dict]:
    """p["stories"] follows the folders. Returns the story of every folder that is built."""
    have = p.get("stories") or []
    by_folder = {s.get(FOLDER): s for s in have}
    out: list[dict] = []
    built = {}
    for story in live:
        rec = by_folder.get(story["name"]) or {"id": stories.next_id([*have, *out], "US"), FOLDER: story["name"]}
        rec.update(title=story["title"], description=story["sentence"],
                   requirements=[handles[r["name"]] for r in story["requirements"]])
        built[story["name"]] = rec
        out.append(rec)
    p["stories"] = out
    return built


def _features(p: dict, live: list[dict], built: dict[str, dict], report: dict) -> None:
    """The plan's features follow the stories: a new story is a feature at the end, a story whose requirements
    changed is designed and built again, a story that is no longer agreed is no feature any more (one somebody
    worked on keeps its place, with nothing left to check)."""
    plan = p.get("plan") or {}
    feats = plan.get("features")
    if not feats:
        return
    known = {r["id"] for r in p["requirements"]}
    touched = {built[s["name"]]["id"] for s in live
               if any(r["name"] in report["changed"] + report["added"] for r in s["requirements"])}
    by_folder = {f[FOLDER]: f for f in feats if f.get(FOLDER)}
    for story in live:
        rec, f = built[story["name"]], by_folder.get(story["name"])
        if f is None:
            sid = f"F{max(int(x['id'][1:]) for x in feats) + 1}"
            feats.append({"id": sid, "goal": story["title"], "stories": [rec["id"]], FOLDER: story["name"],
                          "requirements": list(rec["requirements"]), "status": "todo", "rounds": 0})
            report["stories"].append(story["name"])
            continue
        f["goal"] = story["title"]
        if rec["id"] in touched or set(f["requirements"]) != set(rec["requirements"]):
            f["requirements"] = list(rec["requirements"])
            f["designed"] = False
            if f["status"] in FINISHED:
                f["status"] = "todo"
    worked = {t["feature"] for t in p.get("tickets") or []}
    for f in [f for f in feats if f.get(FOLDER) and f[FOLDER] not in built]:
        if f["status"] == "todo" and f["id"] not in worked:
            feats.remove(f)
        else:
            f["stories"] = []
    told = {s["id"] for s in p.get("stories") or []}
    for f in feats:
        f["requirements"] = [r for r in f["requirements"] if r in known]
        f["stories"] = [s for s in f.get("stories") or [] if s in told]


def sync(p: dict, root: Path, now: float | None = None) -> dict:
    """Bring the project in line with its requirement files, in place. Returns what changed: the requirement files
    `added`, `changed` and `removed` (by path), and the `stories` that became features."""
    report: dict[str, list[str]] = {"added": [], "changed": [], "removed": [], "stories": []}
    p.setdefault("requirements", [])
    live = agreed_stories(p, root, now)
    p["req_next"] = _last(p)
    handles = _requirements(p, live, report)
    built = _stories(p, live, handles)
    for r in p["requirements"]:
        r["stories"] = [s["id"] for s in p["stories"] if r["id"] in s["requirements"]]
    _features(p, live, built, report)
    return report


def renamed(p: dict, old: str, new: str) -> None:
    """A requirement file or a story's folder has another name: the project goes on with the same requirements, stories
    and entry points under it."""
    def to(name: str) -> str:
        return new + name[len(old):] if name == old or name.startswith(f"{old}/") else name
    for r in p.get("requirements") or []:
        if r.get(FILE):
            r[FILE] = to(r[FILE])
    for x in [*(p.get("stories") or []), *((p.get("plan") or {}).get("features") or [])]:
        if x.get(FOLDER):
            x[FOLDER] = to(x[FOLDER])
    p["agreed"] = {to(name): at for name, at in (p.get("agreed") or {}).items()}
    plan = p.get("stub_plan") or {}
    for part in (plan, *plan.get("aside", {}).values()):
        part["links"] = {entry: [to(r) for r in reqs] for entry, reqs in (part.get("links") or {}).items()}


def said(report: dict) -> str:
    """A report in one line, "" when nothing changed."""
    parts = [f"{len(report[k])} {what}: {', '.join(report[k])}" for k, what in (
        ("added", "new"), ("changed", "changed"), ("removed", "no longer agreed"),
        ("stories", "stories to build"))
        if report[k]]
    return "; ".join(parts)


def done(p: dict, root: Path) -> list[str]:
    """Write `status: done` into the file of every requirement that passed its check and its review. Returns their
    paths. Only code does this."""
    out = []
    for r in p.get("requirements") or []:
        file = root / requirement_files.ROOT / f"{r.get(FILE)}.md"
        if not r.get(FILE) or not (r.get("result") or {}).get("passed") or not file.is_file():
            continue
        text = file.read_text(errors="replace")
        if requirement_files.content(text)["status"] == "agreed":
            file.write_text(requirement_files.with_status(text, "done"))
            out.append(r[FILE])
    return out
