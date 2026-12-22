"""Filling stubs: a design becomes the stub plan, and a stub climbs the ladder one step at a time until its gate
passes. Orchestration only: the stubs are read and written by workspace/stubs.py, gated by workspace/stubgate.py, and
their states are kept by project/stub_plan.py.

  take_design   after a designer's run: the empty bodies are marked, the plan follows the code
  tested        the Verifier's locked test of a stub
  step          one try of one stub: "filled", "failed" (the next step is due), "blocked" (it waits for another
                stub, no try counted) or "user" (every step is used up). A worker with tools may dispute from its
                first run; at the dispute step code asks the Verifier and the designer itself, before the worker
  fill          steps until the stub is filled or cannot go on by itself
  reviewed      the Reviewer's verdict on the bodies of a requirement
  kept          what a ticket worker's changes did to the design (the finish gate asks)
  worker_disputes  the designer's and the Verifier's answers for a worker on a ticket

stub_plan.ready(plan) names the stubs that may be filled side by side; who runs them, and in which lane, is the
loop's. Two bodies for one file never collide: code puts each into the file as it is then, under the file's lock.
"""
import re
import threading
from collections.abc import Callable, Iterable
from pathlib import Path

from ..agents.briefs import req_brief
from ..agents.designer import Designer
from ..agents.stubs import LeafBuilder, Stub, StubWorker
from ..agents.verifier import ContractVerifier
from ..core import config, store
from ..project import filed, stub_plan, system_files
from ..workspace import clones, stubgate, stubs
from ..workspace.shell import PROTECTED

_TESTS = re.compile(re.escape(PROTECTED) + r"/acceptance/[\w./-]+")
_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()


def _lock(ws: Path, file: str) -> threading.Lock:
    with _guard:
        return _locks.setdefault(f"{ws}:{file}", threading.Lock())


def _plan(p: dict) -> dict:
    plan: dict = p.setdefault("stub_plan", stub_plan.new())
    return plan


def designed(p: dict) -> bool:
    """Whether the project has a design: workers keep it, and its stubs are the pieces of the work."""
    return bool((p.get("stub_plan") or {}).get("stubs"))


# What every design run is told besides: where a story's functions may already stand.
EXISTS = ("\n\nThe skeleton of the system exists. A function this story needs that only says 'not implemented yet' is "
          "yours to design, not to implement: give it its full typed signature and its docstring, and leave "
          "`raise NotImplementedError` as its body. Leave the placeholders of other features as they are.")


def design_brief(p: dict, feature: dict, systems: list[dict] | None = None) -> str:
    """What the designer designs from when the story is not a folder of requirement files: the systems the user
    agreed (without them, the plan as the system), and the story's requirements in full."""
    plan = p["plan"]
    reqs = [r for r in p["requirements"] if r["id"] in feature["requirements"]]
    layout = ", ".join((plan.get("structure") or {}).get("layout") or []) or "-"
    agreed = "".join(f"--- {system_files.ROOT}/{s['name']}.md\n{s['text']}\n\n" for s in systems or [])
    return (f"THE SYSTEM:\n{agreed}Stack: {plan.get('stack', '')}\nLayout: {layout}\n"
            f"CONTRACT:\n{plan.get('contract', '')}\n\n"
            f"THE STORY ({feature['id']}): {feature.get('goal', '')}\n\nITS REQUIREMENTS (link entry points to these "
            f"ids):\n" + "\n\n".join(req_brief(r) for r in reqs))


def _designer(pid: str, s: dict, **kw) -> Designer:
    """The designer of a stub's story, as the story was designed (stubstory._runs): from its requirement files and
    its system's file, or from the story's requirements as the project has them."""
    p = store.load(pid)
    feature = next((f for f in (p.get("plan") or {}).get("features") or [] if f["id"] == s["story"]), None)
    if feature is None:
        return Designer(pid, s["system"], s["story"], **kw)
    systems = system_files.agreed(store.workspace(pid))
    if feature.get(filed.FOLDER) and any(x["name"] == s["system"] for x in systems):
        return Designer(pid, s["system"], feature[filed.FOLDER], **kw)
    return Designer(pid, s["system"], s["story"], brief=design_brief(p, feature, systems),
                    known=set(feature["requirements"]), **kw)


def take_design(pid: str, system: str, story: str, links: dict[str, list[str]], typecheck: str = "") -> list[str]:
    """The stubs a design run left are the plan's now: the empty functions its entry points reach. Returns the
    filled stubs that are unfilled again."""
    ws = store.workspace(pid)
    found = stubs.read(ws)

    def change(p: dict) -> list[str]:
        plan = _plan(p)
        stub_plan.link(plan, links)
        plan["typecheck"] = typecheck or plan["typecheck"]
        return stub_plan.sync(plan, found, system, story, only_linked=True)
    reopened = store.mutate(pid, change)
    stubs.mark(ws, set(store.load(pid)["stub_plan"]["stubs"]))
    return reopened


def tested(pid: str, name: str, check: str) -> None:
    store.mutate(pid, lambda p: _plan(p)["stubs"][name].update(check=check, proved=stubgate.PROOF))


def red_first(ws: Path, name: str) -> Callable[[str], str]:
    """The Verifier's question about a command it is about to register for the stub: why it proves nothing."""
    return lambda command: stubgate.proves_nothing(ws, name, command, int(config.COMMAND_TIMEOUT))


def asked(ws: Path, name: str) -> Callable[[str], str]:
    """Everything the Verifier is asked about a command it is about to register for the stub: whether it proves
    anything (red_first), and whether the refusals it expects are the ones the contract lines state."""
    return lambda command: red_first(ws, name)(command) or stubgate.misstates(ws, name, command)


def counts(pid: str, ws: Path, name: str, check: dict | None) -> dict | None:
    """The check the Verifier registered for the stub, None when it passes on the empty stub: it is not taken (the
    Verifier was told so once and registered the same files again)."""
    if check and check.get("command") and red_first(ws, name)(check["command"]):
        store.emit(pid, "warn", f"{name}: the test the Verifier registered (`{check['command']}`) says nothing "
                                f"about a body (it passes on the empty stub, expects its NotImplementedError, or "
                                f"fails without reaching it), so it is not taken", stub=name)
        return None
    if check and check.get("command") and (why := stubgate.misstates(ws, name, check["command"])):
        store.emit(pid, "warn", f"{name}: the test the Verifier registered (`{check['command']}`) does not fit the "
                                f"stub's contract lines, so it is not taken: {why.removeprefix('error: ')}", stub=name)
        return None
    return check


def unproven(pid: str) -> list[str]:
    """Repair, before a story's stubs are tested and filled. A stub recorded as filled whose body is still empty is
    unfilled again, and a test that proves nothing on the empty stub (stubgate.proves_nothing) is dropped: the
    Verifier writes it again, and the stub's ladder starts over (its tries were judged by a test that failed every
    real body). Each test is tried once. Returns the stubs that changed."""
    ws = store.workspace(pid)
    plan = store.load(pid).get("stub_plan") or stub_plan.new()
    empty = {f.name for f in stubs.read(ws) if f.empty}
    mine = {n: s for n, s in plan["stubs"].items() if n in empty}
    back = sorted(n for n, s in mine.items() if s["state"] == stub_plan.FILLED)
    tried = {n: bool(red_first(ws, n)(s["check"])) for n, s in sorted(mine.items())
             if s["check"] and s.get("proved") != stubgate.PROOF}  # also what an older rule took
    void = [n for n, green in tried.items() if green]
    if not back and not tried:
        return []

    def change(p: dict) -> None:
        stubs_ = _plan(p)["stubs"]
        for n in back:
            stub_plan.reject(_plan(p), n, stubgate.EMPTY.format(name=n))
        for n, green in tried.items():
            stubs_[n].update({"check": "", "step": 0, "failure": ""} if green else {"proved": stubgate.PROOF})
    store.mutate(pid, change)
    if back:
        store.emit(pid, "warn", f"Recorded as filled, but the body is still a stub; unfilled again: "
                                f"{', '.join(back)}")
    if void:
        store.emit(pid, "warn", f"Locked test(s) that say nothing about a body (they pass on the empty stub, "
                                f"expect its NotImplementedError, or fail without reaching it) are dropped and "
                                f"written again: {', '.join(void)}")
    return sorted({*back, *void})


def _brief(ws: Path, name: str, check: str) -> Stub:
    """What whoever fills the stub gets: the stub as it stands, the system's signatures, its tests."""
    file, symbol = name.split(":")
    return Stub(name, file, stubs.source((ws / file).read_text(errors="replace"), symbol),
                stubs.signatures(stubs.read(ws)), f"{_tests_of(ws, check)}\n\nThey run with: {check}")


def _tests_of(ws: Path, check: str) -> str:
    """The locked test files a check runs, each under its path."""
    return "\n\n".join(f"{t}:\n{(ws / t).read_text(errors='replace')}" for t in dict.fromkeys(_TESTS.findall(check))
                       if (ws / t).is_file())


def _put(ws: Path, name: str, body: str) -> None:
    file, symbol = name.split(":")
    with _lock(ws, file):
        (ws / file).write_text(stubs.splice((ws / file).read_text(errors="replace"), symbol, body))


def emptied(pid: str, names: Iterable[str]) -> list[str]:
    """Functions a designer gave a body are stubs again: the contract is signatures, and a body is written against
    tests of its docstring. Returns the names."""
    ws = store.workspace(pid)
    out = sorted(names)
    for name in out:
        _put(ws, name, stubs.empty_body(name))
    if out:
        store.emit(pid, "info", f"The designer wrote {len(out)} body(ies) itself; they are stubs again, for a "
                                f"builder to fill: {', '.join(out)}")
    return out


def _leaf(pid: str, ws: Path, stub: Stub, failure: str, big: bool) -> str:
    body = LeafBuilder(pid).fill(stub, failure, big)
    _put(ws, stub.name, body)
    return body


def _worker(pid: str, ws: Path, stub: Stub, failure: str, should_stop: Callable[[], bool]) -> str:
    """A run with tools on the stub's file. Only the body of the stub and the imports it added are taken from it:
    whatever else it changed in the file is as it was before. (A worker filled merge_recipes with a `Dict` it
    imported; the import was dropped with the rest, and the gate failed on the name.) What it said at the end is kept
    for the dispute step."""
    path, symbol = ws / stub.file, stub.name.split(":")[1]
    with _lock(ws, stub.file):
        before = [path.read_text(errors="replace")]  # the dispute of a signature replaces it
        answers = _disputes(pid, ws, stub, before)  # from its first run on: its skill names the dispute
        try:
            ran, _ = StubWorker(pid, stub, failure, disputes=answers, should_stop=should_stop).build()
            left = path.read_text(errors="replace")
            body = stubs.body_of(left, symbol)
        except ValueError:
            path.write_text(before[0])
            raise
        path.write_text(stubs.add_imports(stubs.splice(before[0], symbol, body), stubs.imports(left)))
    store.mutate(pid, lambda p: _plan(p)["stubs"].get(stub.name, {}).update(said=str(ran.get("result") or "")))
    return body


def _disputes(pid: str, ws: Path, stub: Stub, before: list[str]) -> dict[str, Callable[[str], str]]:
    """The tools of the ladder's dispute step: the designer and the Verifier answer in the worker's run."""
    name, path = stub.name, ws / stub.file

    def open_(what: str) -> dict:
        def change(p: dict) -> dict:
            stub_plan.dispute(_plan(p), name, what)
            s: dict = _plan(p)["stubs"][name]
            return s
        return store.mutate(pid, change)

    def close(found: list[stubs.Found] | None, s: dict, check: str = "") -> bool:
        """The dispute is decided, whatever its run did: the plan follows the code, the stub goes on."""
        def decide(p: dict) -> bool:
            plan = _plan(p)
            if found is not None:
                stub_plan.sync(plan, found, s["system"], s["story"], only_linked=True)
            now = plan["stubs"].get(name)
            if now is None:
                return True
            now["check"] = check or now["check"]
            stub_plan.decided(plan, name, now["signature"] != s["signature"])
            return bool(now["signature"] != s["signature"])
        return store.mutate(pid, decide)

    def signature(reason: str) -> str:
        s, said = open_("signature"), "the designer did not answer"
        path.write_text(before[0])
        try:
            said = _designer(pid, s).review_dispute(name, reason)
        finally:
            changed = close(stubs.read(ws), s)
            stubs.mark(ws, set(store.load(pid)["stub_plan"]["stubs"]))
            before[0] = path.read_text(errors="replace")
        return (f"{said}\n\n" + ("The signature changed." if changed else "The signature stays as it is.")
                + f" {stub.file} is as the designer left it: read your stub again, then write its body.")

    def test(reason: str) -> str:
        s, check = open_("test"), None
        try:
            clones.sync_checks(pid)
            check, said = ContractVerifier(pid, name, stub.source, stub.signatures, check={"command": s["check"]},
                                           unbuilt=asked(ws, name)).review_dispute(reason)
            check = counts(pid, ws, name, check)
        finally:
            if not check:
                clones.sync_checks(pid)  # a revision that is not taken does not stay on disk either: see _gate
            close(None, s, (check or {}).get("command", ""))
        if check:
            clones.publish_checks(pid, f"{name}: test revised after a dispute")
        return f"{said}\n\n" + ("The test changed: run it again." if check else "The test stays as it is.")

    return {"dispute_signature": signature, "dispute_test": test}


def step(pid: str, name: str, should_stop: Callable[[], bool] = lambda: False) -> str:
    """One try of the stub, at the next step of its ladder."""
    ws = store.workspace(pid)
    n = store.mutate(pid, lambda p: stub_plan.begin(_plan(p), name))
    if n >= stub_plan.USER:
        store.emit(pid, "warn", f"{name} was not filled by any step: it waits for you", stub=name)
        return "user"
    if n == stub_plan.DISPUTE and (out := _asked(pid, ws, name)):
        return out
    s = store.load(pid)["stub_plan"]["stubs"][name]
    stub = _brief(ws, name, s["check"])
    try:
        body = _leaf(pid, ws, stub, s["failure"], n == stub_plan.BIG) if n <= stub_plan.BIG else \
            _worker(pid, ws, stub, s["failure"], should_stop)
    except ValueError as e:  # an answer that is no body counts as a try
        why = f"refused: {e}"
        store.mutate(pid, lambda p: stub_plan.failed(_plan(p), name, why))
        return "failed"
    res = _gate(pid, ws, name)
    if res is None:  # a dispute removed it
        return "failed"
    if res.passed:
        store.mutate(pid, lambda p: stub_plan.fill(_plan(p), name))
        store.emit(pid, "info", f"{name} filled at step {n}", stub=name)
        return "filled"
    _put(ws, name, stubs.empty_body(name))
    if res.blocked:
        store.mutate(pid, lambda p: stub_plan.not_counted(_plan(p), name, res.blocked))
        return "blocked"
    store.mutate(pid, lambda p: stub_plan.failed(_plan(p), name, f"YOUR LAST BODY:\n{body}\n\n{res.output}", body))
    return "failed"


def _gate(pid: str, ws: Path, name: str) -> stubgate.Result | None:
    """The stub's gate, None when the stub is gone. A typecheck that fails only for an import it names is repaired by
    code, once: the import goes to the top of the file, and the gate runs again.
    It runs the locked tests as they were registered (clones.sync_checks), whatever a run wrote in their place. (In
    a dispute the Verifier of RecipeService.create_recipe emptied four cases of its test; register_check refused
    that four times, the file stayed, and the stub was filled against it.)"""
    plan = store.load(pid)["stub_plan"]
    if name not in plan["stubs"]:
        return None
    clones.sync_checks(pid)
    check, typecheck, limit = plan["stubs"][name]["check"], plan["typecheck"], int(config.COMMAND_TIMEOUT)
    res = stubgate.run(ws, name, check, typecheck, limit)
    if not res.passed and not res.blocked and (need := stubgate.missing_imports(res.output)):
        file = name.split(":")[0]
        with _lock(ws, file):
            (ws / file).write_text(stubs.add_imports((ws / file).read_text(errors="replace"), need))
        store.emit(pid, "info", f"{name}: added {'; '.join(need)}", stub=name)
        res = stubgate.run(ws, name, check, typecheck, limit)
    if res.note:
        store.emit(pid, "warn", f"{name}: {res.note}", stub=name)
    return res


EVIDENCE = ("Four tries by two models did not pass the locked tests of {name}. Decide whether a correct body can pass "
            "them from what the stub says alone: a test that expects a value the signature and the docstring do not "
            "determine (an assumption only the test makes) is wrong, or the stub lacks a parameter or a sentence.\n\n"
            "{failure}{said}")
SAID_TAIL = 1500


def _still_fails(pid: str, ws: Path, name: str, body: str) -> bool:
    """Whether the stub's last body fails the test as the Verifier revised it: the revision settled nothing. False
    without a body to try. (A Verifier wrote its file again with the status code its dispute was about, the file
    counted as changed, and the designer was never asked about a signature no body could meet.)"""
    if not body.strip():
        return False
    try:
        _put(ws, name, body)
        res = _gate(pid, ws, name)
        _put(ws, name, stubs.empty_body(name))
    except ValueError:  # the stub is gone, or the body is none
        return False
    return res is not None and not res.passed and not res.blocked


def _asked(pid: str, ws: Path, name: str) -> str:
    """The ladder's dispute step, opened by code: the Verifier looks at its test and, when the test stays (or the
    last body fails the revised one as well), the designer at the signature; a stub with a new signature gets its
    test written again. Then one answer of the designer's model for the stub as it is now. "filled", "blocked", or
    "" when a worker with tools has to go on.
    (The worker on scale_recipe wrote twice that the tests assume a recipe for two servings, which no parameter
    gives, loaded the skill of the dispute, and never called its tool.)"""
    s = store.load(pid)["stub_plan"]["stubs"][name]
    said = f"\n\nWHAT THE LAST WORKER SAID:\n{s['said'][-SAID_TAIL:]}" if s.get("said") else ""
    evidence = EVIDENCE.format(name=name, failure=s["failure"], said=said)
    stub, path, tests = _brief(ws, name, s["check"]), ws / name.split(":")[0], _tests_of(ws, s["check"])
    with _lock(ws, stub.file):
        answer = _disputes(pid, ws, stub, [path.read_text(errors="replace")])["dispute_test"](evidence)
        check = _check(pid, name)
        kept = check == s["check"] and _tests_of(ws, check) == tests
    fails = not kept and bool(check) and _still_fails(pid, ws, name, s.get("body", ""))  # takes the lock itself
    if kept or fails:  # the test settles nothing: is it the signature?
        how = "KEEPS ITS TEST" if kept else "REVISED ITS TEST, AND THE LAST BODY FAILS IT AS WELL"
        with _lock(ws, stub.file):
            ask = _disputes(pid, ws, stub, [path.read_text(errors="replace")])
            answer += "\n\n" + ask["dispute_signature"](f"{evidence}\n\nTHE VERIFIER {how}:\n{answer}")
            check = _check(pid, name)
            if check is None:
                return "failed"  # the designer took the stub away
            now = _brief(ws, name, check)
            if now.source != stub.source:  # the tests were written against the old signature
                again = _disputes(pid, ws, now, [path.read_text(errors="replace")])
                answer += "\n\n" + again["dispute_test"](
                    f"The designer changed {name} after a dispute. Write its tests for the stub as it is now.")
    store.emit(pid, "dispute", f"{name}: four tries failed, its test and signature were looked at again", stub=name)
    check = _check(pid, name)
    if check is None:
        return "failed"
    try:
        body = _leaf(pid, ws, _brief(ws, name, check), f"{s['failure']}\n\nSINCE THEN:\n{answer}", True)
    except ValueError:
        return ""
    res = _gate(pid, ws, name)
    if res is not None and res.passed:
        store.mutate(pid, lambda p: stub_plan.fill(_plan(p), name))
        store.emit(pid, "info", f"{name} filled at step {stub_plan.DISPUTE}, after the dispute", stub=name)
        return "filled"
    if res is None:
        return "failed"
    _put(ws, name, stubs.empty_body(name))
    if res.blocked:
        blocked = res.blocked
        store.mutate(pid, lambda p: stub_plan.not_counted(_plan(p), name, blocked))
        return "blocked"
    why = f"YOUR LAST BODY:\n{body}\n\n{res.output}\n\nSINCE THE DISPUTE:\n{answer}"
    store.mutate(pid, lambda p: stub_plan.so_far(_plan(p), name, why))  # the step goes on with a worker with tools
    return ""


def _check(pid: str, name: str) -> str | None:
    """The command of the stub's tests as the plan has it now, None when the stub is gone."""
    s = store.load(pid)["stub_plan"]["stubs"].get(name)
    return None if s is None else str(s["check"])


def fill(pid: str, name: str, should_stop: Callable[[], bool] = lambda: False) -> str:
    """Climb until the stub is filled, waits for another stub, or needs the user. "stopped" when the job was."""
    while not should_stop():
        if (out := step(pid, name, should_stop)) != "failed":
            return out
    return "stopped"


def reviewed(pid: str, requirement: str, verdict: dict) -> list[str]:
    """The Reviewer's verdict on the bodies of a requirement. Returns the stubs that are unfilled again: those it
    named, or every stub of the requirement when it failed without naming one."""
    if verdict.get("passed"):
        return []
    ws = store.workspace(pid)
    plan = store.load(pid)["stub_plan"]
    serving = stub_plan.serving(plan, requirement)
    named = [n for n in serving if n in str(verdict.get("tickets") or "")] or serving
    back = [n for n in named if plan["stubs"][n]["state"] == stub_plan.FILLED]
    finding = f"THE REVIEWER REJECTED YOUR LAST BODY:\n{verdict.get('fix_instructions') or verdict.get('evidence')}"
    for n in back:
        _put(ws, n, stubs.empty_body(n))

    def change(p: dict) -> None:
        for n in back:
            stub_plan.reject(_plan(p), n, finding)
    store.mutate(pid, change)
    return back


OUTPUT_TAIL = 1500


def kept(pid: str, changed: list[str]) -> list[str]:
    """What a ticket worker's changes did to the design, one line per broken stub, each with what to do about it: a
    stub that is gone, a signature that changed, a filled stub in a file of `changed` that fails its own gate. []
    when the design is kept."""
    ws = store.workspace(pid)
    plan = store.load(pid).get("stub_plan") or stub_plan.new()
    found = {f.name: f for f in stubs.read(ws)}
    out = []
    for name, s in sorted(plan["stubs"].items()):
        now = found.get(name)
        if now is None:
            out.append(f"{name} is gone. It is a stub of the design: put it back with edit_file, or the whole file "
                       f"with undo_changes.")
        elif not stub_plan.same_signature(now.signature, s["signature"]):
            out.append(f"the signature of {name} changed. The design says:\n{s['signature']}\nPut it back. If "
                       f"the designed signature is wrong, dispute it afterwards: dispute_signature (skill "
                       f"`designed-code`).")
        elif s["state"] == stub_plan.FILLED and s["file"] in changed:
            res = stubgate.run(ws, name, s["check"], plan["typecheck"])
            if not res.passed:
                out.append(f"{name} fails its own tests (`{s['check']}`):\n{res.output[-OUTPUT_TAIL:]}\nFix its "
                           f"body. If the test is wrong, dispute it: dispute_test (skill `designed-code`).")
    return out


def worker_disputes(pid: str,
                    should_stop: Callable[[], bool] = lambda: False) -> dict[str, Callable[[str, str], str]]:
    """dispute_signature and dispute_test for a worker on a ticket, each (stub, reason) -> the answer. The designer
    changes a signature in the worker's workspace; the plan follows the code, and a filled stub whose signature (or one
    it calls) changed is unfilled again: the story fills it after the tickets."""
    def record(name: str) -> tuple[dict | None, str]:
        found = (store.load(pid).get("stub_plan") or {}).get("stubs") or {}
        if name in found:
            return found[name], ""
        return None, f"error: {name!r} is no stub of the design. Its stubs: {', '.join(sorted(found)) or '(none)'}"

    def signature(name: str, reason: str) -> str:
        ws = store.workspace(pid)
        s, err = record(name)
        if s is None:
            return err
        now = next((f for f in stubs.read(ws) if f.name == name), None)
        if now is None or not stub_plan.same_signature(now.signature, s["signature"]):
            return (f"error: {name} is not as it was designed. Put it back first (edit_file, or undo_changes for the "
                    f"whole file), then dispute it again: the designer changes a signature, not you. The design "
                    f"says:\n{s['signature']}")
        said, system, story = "the designer did not answer", s["system"], s["story"]
        try:
            said = _designer(pid, s, should_stop=should_stop).review_dispute(name, reason)
        finally:
            found = stubs.read(ws)
            reopened = store.mutate(pid, lambda p: stub_plan.sync(_plan(p), found, system, story, only_linked=True))
            stubs.mark(ws, set(store.load(pid)["stub_plan"]["stubs"]))
        after, _ = record(name)
        changed = after is None or after["signature"] != s["signature"]
        store.emit(pid, "dispute", f"{name}: signature disputed by a ticket's worker: "
                   + ("changed" if changed else "kept"), stub=name)
        return (f"{said}\n\n" + ("The signature changed: read the file again." if changed
                                  else "The signature stays as it is.")
                + (f" Unfilled again, and filled after your ticket: {', '.join(reopened)}." if reopened else ""))

    def test(name: str, reason: str) -> str:
        ws = store.workspace(pid)
        s, err = record(name)
        if s is None:
            return err
        file, symbol = name.split(":")
        try:
            source = stubs.source((ws / file).read_text(errors="replace"), symbol)
        except (OSError, ValueError):
            return f"error: {name} is not in {file} any more. Put it back first (undo_changes), then dispute its test."
        clones.sync_checks(pid)
        check, said = ContractVerifier(pid, name, source, stubs.signatures(stubs.read(ws)),
                                       check={"command": s["check"]}, unbuilt=asked(ws, name),
                                       should_stop=should_stop).review_dispute(reason)
        check = counts(pid, ws, name, check)
        if check and check.get("command"):
            tested(pid, name, check["command"])
            clones.publish_checks(pid, f"{name}: test revised after a dispute")
        else:
            clones.sync_checks(pid)  # what the Verifier wrote and did not get registered is not the test
        store.emit(pid, "dispute", f"{name}: test disputed by a ticket's worker: "
                   + ("revised" if check else "kept"), stub=name)
        return f"{said}\n\n" + ("The test changed: run it again." if check else "The test stays as it is.")

    return {"dispute_signature": signature, "dispute_test": test}
