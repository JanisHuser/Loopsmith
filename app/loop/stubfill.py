"""Filling stubs: a design becomes the stub plan, and a stub climbs the ladder one step at a time until its gate
passes. Orchestration only: the stubs are read and written by workspace/stubs.py, gated by workspace/stubgate.py, and
their states are kept by project/stub_plan.py.

  take_design   after a designer's run: the empty bodies are marked, the plan follows the code
  tested        the Verifier's locked test of a stub
  step          one try of one stub: "filled", "failed" (the next step is due), "blocked" (it waits for another
                stub, no try counted) or "user" (every step is used up)
  fill          steps until the stub is filled or cannot go on by itself
  reviewed      the Reviewer's verdict on the bodies of a requirement
  kept          what a ticket worker's changes did to the design (the finish gate asks)
  worker_disputes  the designer's and the Verifier's answers for a worker on a ticket

stub_plan.ready(plan) names the stubs that may be filled side by side; who runs them, and in which lane, is the
loop's. Two bodies for one file never collide: code puts each into the file as it is then, under the file's lock.
"""
import re
import threading
from collections.abc import Callable
from pathlib import Path

from ..agents.briefs import req_brief
from ..agents.designer import Designer
from ..agents.stubs import LeafBuilder, Stub, StubWorker
from ..agents.verifier import ContractVerifier
from ..core import config, store
from ..project import stub_plan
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


def design_brief(p: dict, feature: dict) -> str:
    """What the designer designs from, while requirements are not files: the plan as the system, the story's
    requirements in full."""
    plan = p["plan"]
    reqs = [r for r in p["requirements"] if r["id"] in feature["requirements"]]
    layout = ", ".join((plan.get("structure") or {}).get("layout") or []) or "-"
    return (f"THE SYSTEM:\nStack: {plan.get('stack', '')}\nLayout: {layout}\n"
            f"CONTRACT:\n{plan.get('contract', '')}\n\n"
            f"THE STORY ({feature['id']}): {feature.get('goal', '')}\n\nITS REQUIREMENTS (link entry points to these "
            f"ids):\n" + "\n\n".join(req_brief(r) for r in reqs)
            + "\n\nThe skeleton of the system exists. A function this story needs that only says 'not implemented "
              "yet' is yours: make it a stub (typed, a docstring, `raise NotImplementedError`). Leave the "
              "placeholders of other features as they are.")


def _designer(pid: str, s: dict, **kw) -> Designer:
    """The designer of a stub's story, with the story's requirements when they are the project's (project.json)."""
    p = store.load(pid)
    feature = next((f for f in (p.get("plan") or {}).get("features") or [] if f["id"] == s["story"]), None)
    if feature is None:
        return Designer(pid, s["system"], s["story"], **kw)
    return Designer(pid, s["system"], s["story"], brief=design_brief(p, feature),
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
    store.mutate(pid, lambda p: _plan(p)["stubs"][name].update(check=check))


def _brief(ws: Path, name: str, check: str) -> Stub:
    """What whoever fills the stub gets: the stub as it stands, the system's signatures, its tests."""
    file, symbol = name.split(":")
    tests = "\n\n".join(f"{t}:\n{(ws / t).read_text(errors='replace')}" for t in dict.fromkeys(_TESTS.findall(check))
                        if (ws / t).is_file())
    return Stub(name, file, stubs.source((ws / file).read_text(errors="replace"), symbol),
                stubs.signatures(stubs.read(ws)), f"{tests}\n\nThey run with: {check}")


def _put(ws: Path, name: str, body: str) -> None:
    file, symbol = name.split(":")
    with _lock(ws, file):
        (ws / file).write_text(stubs.splice((ws / file).read_text(errors="replace"), symbol, body))


def _leaf(pid: str, ws: Path, stub: Stub, failure: str, big: bool) -> str:
    body = LeafBuilder(pid).fill(stub, failure, big)
    _put(ws, stub.name, body)
    return body


def _worker(pid: str, ws: Path, stub: Stub, failure: str, dispute: bool, should_stop: Callable[[], bool]) -> str:
    """A run with tools on the stub's file. Only the body of the stub is taken from it: whatever else it changed in
    the file is as it was before."""
    path, symbol = ws / stub.file, stub.name.split(":")[1]
    with _lock(ws, stub.file):
        before = [path.read_text(errors="replace")]  # the dispute of a signature replaces it
        answers = _disputes(pid, ws, stub, before) if dispute else None
        try:
            StubWorker(pid, stub, failure, disputes=answers, should_stop=should_stop).build()
            body = stubs.body_of(path.read_text(errors="replace"), symbol)
        except ValueError:
            path.write_text(before[0])
            raise
        path.write_text(stubs.splice(before[0], symbol, body))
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
            check, said = ContractVerifier(pid, name, stub.source, stub.signatures,
                                           check={"command": s["check"]}).review_dispute(reason)
        finally:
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
    s = store.load(pid)["stub_plan"]["stubs"][name]
    stub = _brief(ws, name, s["check"])
    try:
        body = _leaf(pid, ws, stub, s["failure"], n == stub_plan.BIG) if n <= stub_plan.BIG else \
            _worker(pid, ws, stub, s["failure"], n == stub_plan.DISPUTE, should_stop)
    except ValueError as e:  # an answer that is no body counts as a try
        why = f"refused: {e}"
        store.mutate(pid, lambda p: stub_plan.failed(_plan(p), name, why))
        return "failed"
    plan = store.load(pid)["stub_plan"]
    if name not in plan["stubs"]:  # a dispute removed it
        return "failed"
    res = stubgate.run(ws, name, plan["stubs"][name]["check"], plan["typecheck"], int(config.COMMAND_TIMEOUT))
    if res.passed:
        store.mutate(pid, lambda p: stub_plan.fill(_plan(p), name))
        store.emit(pid, "info", f"{name} filled at step {n}", stub=name)
        return "filled"
    _put(ws, name, stubs.empty_body(name))
    if res.blocked:
        store.mutate(pid, lambda p: stub_plan.not_counted(_plan(p), name, res.blocked))
        return "blocked"
    store.mutate(pid, lambda p: stub_plan.failed(_plan(p), name, f"YOUR LAST BODY:\n{body}\n\n{res.output}"))
    return "failed"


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
        elif now.signature != s["signature"]:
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
        if now is None or now.signature != s["signature"]:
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
                                       check={"command": s["check"]}, should_stop=should_stop).review_dispute(reason)
        if check and check.get("command"):
            tested(pid, name, check["command"])
            clones.publish_checks(pid, f"{name}: test revised after a dispute")
        store.emit(pid, "dispute", f"{name}: test disputed by a ticket's worker: "
                   + ("revised" if check else "kept"), stub=name)
        return f"{said}\n\n" + ("The test changed: run it again." if check else "The test stays as it is.")

    return {"dispute_signature": signature, "dispute_test": test}
