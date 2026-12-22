"""The stub plan (no LLM): which stubs exist, what each calls, how far each is, and which entry point serves which
requirement. It is the project's `stub_plan`; change it inside store.mutate.

A stub's state changes only along ALLOWED (move):

  unfilled → filled      the gate passed
  unfilled → blocked     it calls a stub that is not filled yet; it waits
  blocked  → unfilled    every stub it calls is filled
  unfilled → disputed    the builder says the signature or a test is wrong
  disputed → unfilled    the designer (signature) or the Verifier (test) decided
  filled   → unfilled    its signature or one it calls changed, or its gate fails later

A failing stub climbs a ladder of six steps, each once: one call, one more call with the gate's output, the big model,
a run with tools, a dispute, the user. Its step is never set back by itself: a stub that was filled at step 2 and
fails again later goes on at step 3. Only the user, who goes on with a story, gives its stubs the ladder again
(again). A ticket is an unfilled stub; nobody plans them.
"""
import time
from collections.abc import Iterable

from ..workspace.stubs import Found

UNFILLED, FILLED, BLOCKED, DISPUTED = "unfilled", "filled", "blocked", "disputed"
ALLOWED = {(UNFILLED, FILLED), (UNFILLED, BLOCKED), (BLOCKED, UNFILLED), (UNFILLED, DISPUTED), (DISPUTED, UNFILLED),
           (FILLED, UNFILLED)}
LEAF, AGAIN, BIG, TOOLS, DISPUTE, USER = range(1, 7)  # the steps of the ladder
PLACEHOLDER = "not implemented yet ({story})"  # what the skeleton leaves of a story's function (stubstory.SKELETON)


def new() -> dict:
    return {"stubs": {}, "links": {}, "calls": {}, "typecheck": ""}


def move(plan: dict, name: str, to: str, why: str = "") -> None:
    s = plan["stubs"][name]
    if (s["state"], to) not in ALLOWED:
        raise ValueError(f"{name} cannot go from {s['state']} to {to}")
    s["state"], s["why"] = to, why


def _reopen(plan: dict, name: str, why: str) -> bool:
    if plan["stubs"][name]["state"] != FILLED:
        return False
    move(plan, name, UNFILLED, why)
    return True


def same_signature(a: str, b: str) -> bool:
    """Whether two signatures say the same: spaces at the end of a line are no change. (A merge left one more space on
    two empty lines of a docstring; the recipe manager's TKT-115, with every check passing, was refused "the signature
    changed" three times, shown a design that looked letter for letter like its code.)"""
    return [row.rstrip() for row in a.rstrip().split("\n")] == [row.rstrip() for row in b.rstrip().split("\n")]


def sync(plan: dict, found: Iterable[Found], system: str = "", story: str = "", only_linked: bool = False) -> list[str]:
    """Bring the plan in line with the code. A function is taken up when it is found empty, for `system` and `story`
    (the first story that reaches a stub fills it); with only_linked, only when an entry point of the plan reaches
    it: an empty function nobody links yet is a later story's. Returns the filled stubs that are unfilled again: their
    signature changed, one they call changed its signature, or their body is gone."""
    apart = set(plan.get("apart") or [])  # empty before the project began: unfinished on purpose
    found = [f for f in found if f.name not in apart]
    plan["calls"] = {f.name: list(f.calls) for f in found}
    linked = {n for e in plan["links"] for n in _closure(plan, e)} if only_linked else None
    stubs, seen, reopened, changed = plan["stubs"], set(), [], set()
    for f in found:
        s = stubs.get(f.name)
        if s is None and (not f.empty or (linked is not None and f.name not in linked)):
            continue  # code the designer wrote in full, or a placeholder no entry point of the plan reaches
        seen.add(f.name)
        if s is None:
            s = stubs[f.name] = {"file": f.file, "state": UNFILLED, "why": "", "step": 0, "signature": f.signature,
                                 "system": system, "story": story, "check": "", "failure": "", "disputes": 0,
                                 "changed": 0, "started": 0.0, "filled_at": 0.0, "filled_step": 0}
        if not same_signature(s["signature"], f.signature):
            s["signature"] = f.signature
            changed.add(f.name)
            reopened += [f.name] * _reopen(plan, f.name, "its signature changed")
        elif f.empty:
            reopened += [f.name] * _reopen(plan, f.name, "its body is gone")
        s["calls"] = [c for c in f.calls]
    for name in set(stubs) - seen:
        del stubs[name]
    for name, s in stubs.items():
        s["calls"] = [c for c in s["calls"] if c in stubs]
        if changed & set(s["calls"]):
            reopened += [name] * _reopen(plan, name, "a signature it calls changed")
    settle(plan)
    return reopened


def settle(plan: dict) -> None:
    """Let the stubs wait whose callees are not filled, and those go on whose callees are."""
    stubs = plan["stubs"]
    for name, s in stubs.items():
        waits = [c for c in s["calls"] if stubs[c]["state"] != FILLED]
        if s["state"] == UNFILLED and waits:
            move(plan, name, BLOCKED, f"waits for {', '.join(waits)}")
        elif s["state"] == BLOCKED and not waits:
            move(plan, name, UNFILLED)


def order(plan: dict) -> list[str]:
    """The tickets: every stub that is not filled, a stub after the stubs it calls. Stubs that call each other in a
    circle keep the order of their names."""
    stubs, out, placed = plan["stubs"], [], set()
    todo = sorted(n for n, s in stubs.items() if s["state"] != FILLED)
    while todo:
        free = [n for n in todo if all(c in placed or stubs[c]["state"] == FILLED for c in stubs[n]["calls"])]
        for n in free or todo[:1]:
            out.append(n)
            placed.add(n)
            todo.remove(n)
    return out


def ready(plan: dict) -> list[str]:
    """The stubs that may be filled now, side by side: unfilled, tested, not waiting for the user. None of them calls
    another: a stub whose callee is not filled is blocked."""
    return [n for n in order(plan) if (s := plan["stubs"][n])["state"] == UNFILLED and s["check"] and s["step"] < USER]


def untested(plan: dict) -> list[str]:
    """The stubs without a locked test: their tickets do not start."""
    return sorted(n for n, s in plan["stubs"].items() if s["state"] != FILLED and not s["check"])


def waiting(plan: dict) -> list[str]:
    """The stubs that went through every step: only the user can go on."""
    return sorted(n for n, s in plan["stubs"].items() if s["state"] != FILLED and s["step"] >= USER)


def again(plan: dict, story: str) -> list[str]:
    """The user goes on with a story: its stubs that went through every step climb the ladder again. Returns them."""
    out = [n for n in waiting(plan) if plan["stubs"][n]["story"] == story]
    for n in out:
        plan["stubs"][n]["step"] = 0
    return out


# ---- one try

def begin(plan: dict, name: str, now: float | None = None) -> int:
    """The step the next try of this stub is: one above its last, never above USER. The try counts from here."""
    s = plan["stubs"][name]
    s["step"] = min(s["step"] + 1, USER)
    s["started"] = s["started"] or (now or time.time())
    return int(s["step"])


def failed(plan: dict, name: str, failure: str, body: str = "") -> None:
    """body: the body that failed, kept so that a revised test can be tried on it."""
    plan["stubs"][name].update(failure=failure, body=body)


def not_counted(plan: dict, name: str, on: Iterable[str]) -> None:
    """Its tests reached empty stubs: no failed try. It waits for them, whatever its docstring said it calls."""
    s = plan["stubs"][name]
    s["step"] = max(s["step"] - 1, 0)
    s["calls"] = list(dict.fromkeys([*s["calls"], *(c for c in on if c in plan["stubs"])]))
    settle(plan)


def fill(plan: dict, name: str, now: float | None = None) -> None:
    s = plan["stubs"][name]
    move(plan, name, FILLED)
    s.update(failure="", filled_at=now or time.time(), filled_step=s["step"])
    settle(plan)


def dispute(plan: dict, name: str, what: str) -> None:
    move(plan, name, DISPUTED, what)
    plan["stubs"][name]["disputes"] += 1


def decided(plan: dict, name: str, changed: bool) -> None:
    move(plan, name, UNFILLED)
    plan["stubs"][name]["changed"] += changed


# ---- entry points and requirements

def link(plan: dict, links: dict[str, list[str]]) -> None:
    """An entry point keeps the requirements earlier stories linked it to."""
    for entry, reqs in links.items():
        have = plan["links"].setdefault(entry, [])
        have += [r for r in reqs if r not in have]


def _closure(plan: dict, entry: str) -> list[str]:
    """Every function an entry point reaches, itself included, stub or not."""
    calls, out, todo = plan["calls"], [], [entry]
    while todo:
        n = todo.pop()
        if n in calls and n not in out:
            out.append(n)
            todo += calls[n]
    return out


def reached(plan: dict, entry: str) -> list[str]:
    """The stubs an entry point reaches, itself included when it is one."""
    return sorted(n for n in _closure(plan, entry) if n in plan["stubs"])


def gaps(plan: dict, agreed: Iterable[str]) -> list[str]:
    """Why a design is not accepted: an agreed requirement without an entry point, a stub no entry point reaches."""
    linked = {r for reqs in plan["links"].values() for r in reqs}
    hit = {n for e in plan["links"] for n in reached(plan, e)}
    return [*(f"the requirement {r} has no entry point: write `# @serves {r}` above the function that serves it"
              for r in agreed if r not in linked),
            *(f"the entry point {e} is no function of the project: name it as file:name or file:Class.method"
              for e in sorted(plan["links"]) if e not in plan["calls"]),
            *(f"no entry point reaches the stub {n}: link the entry point that needs it, or remove it"
              for n in sorted(set(plan["stubs"]) - hit))]


def left_out(found: Iterable[Found], entries: Iterable[str], story: str) -> list[str]:
    """The functions of this story a design left out: still the skeleton's placeholder ("not implemented yet
    (<story>)") and reached from no entry point, so no stub of the plan. Only a stub gets a body, so nobody writes
    theirs, and a stub that needs one can pass no test. (RecipeManager2's first story: the six endpoints were stubs,
    the six service functions they pass on to stayed placeholders, and the first stub went through every step of
    its ladder in eight minutes.)"""
    found = list(found)
    calls = {"calls": {f.name: list(f.calls) for f in found}}
    hit = {n for e in entries for n in _closure(calls, e)}
    mine = PLACEHOLDER.format(story=story)
    return sorted(f.name for f in found if f.empty and mine in f.says and f.name not in hit)


def say_left_out(name: str, story: str) -> str:
    """The gap a left-out function is, with what the designer does about it."""
    return (f"{name} still says \"{PLACEHOLDER.format(story=story)}\": it is this story's, and no entry point "
            f"reaches it, so nobody writes its body and whatever calls it cannot pass a test. Give it its typed "
            f"signature and its docstring, and name it in a contract line above the stub that calls it "
            f"(`# @calls {name.split(':')[1]}`). Delete it when the story does not need it")


def drop_story(plan: dict, story: str, requirements: set[str], found: Iterable[Found]) -> list[str]:
    """The design of a story is thrown away: its stubs and its entry points go (requirements: every name the links know
    its requirements by). A stub of another story is again as the development branch has it (`found`), filled, whatever
    this design did to it. Returns the checks nobody runs any more."""
    stubs, now = plan["stubs"], {f.name: f for f in found}
    gone = [stubs.pop(n)["check"] for n in [n for n, s in stubs.items() if s["story"] == story or n not in now]]
    for name, s in stubs.items():
        s.update(signature=now[name].signature, calls=[c for c in now[name].calls if c in stubs], state=FILLED, why="")
    left = {e: [r for r in reqs if r not in requirements] for e, reqs in plan["links"].items()}
    plan["links"] = {e: reqs for e, reqs in left.items() if reqs}
    plan["calls"] = {n: list(f.calls) for n, f in now.items()}
    kept = {s["check"] for s in stubs.values()}
    return [c for c in gone if c and c not in kept]


# ---- what is measured

def measures(plan: dict, story: str = "") -> dict:
    """Stubs filled per minute (from the first try to the last fill), how far the stubs went, and the disputes; of one
    story, or of the project."""
    rows = [s for s in plan["stubs"].values() if not story or s["story"] == story]
    done = [s for s in rows if s["state"] == FILLED and s["filled_at"]]
    minutes = (max(s["filled_at"] for s in done) - min(s["started"] for s in done)) / 60 if done else 0.0
    return {"stubs": len(rows), "filled": len(done),
            "per_minute": round(len(done) / minutes, 2) if minutes > 0 else 0.0,
            "at_step": {step: sum(s["filled_step"] == step for s in done) for step in range(LEAF, USER)},
            "first_call": round(100 * sum(s["filled_step"] == LEAF for s in done) / len(done)) if done else 0,
            "disputes": sum(s["disputes"] for s in rows), "changed": sum(s["changed"] for s in rows)}
