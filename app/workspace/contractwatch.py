"""Holding a body to its contract lines while its tests run (no LLM). The tests of a stub run under the watcher of
its language (watchers/<language>/), which reports which project functions each function called and which exception
left each one; here the command gets the watcher, the report is read back, and it is compared with what the stub
states. The comparison knows no language: every watcher reports in the same shape.

Python (pytest) only so far: the command of a stub in another language is not wrapped (wrap gives it back unchanged).
"""
import json
from typing import Any

from . import contracts, stubs, watchers

MARK = "---- loopsmith contract watch ----"
UNWATCHED = ("the tests ran without the contract watch (no watcher for this test command, or it did not report): what "
             "the body calls and refuses was not checked this time")


def wrap(check: str, file: str) -> str:
    """The test command of a stub in `file` with the watcher of its language around it; unchanged when there is
    none."""
    watcher = watchers.for_file(file)
    return watcher.wrap(check, MARK) if watcher else check


def lost(output: str, file: str) -> bool:
    """Whether the watcher of the stub's language failed itself in this run: the tests are then run without it."""
    watcher = watchers.for_file(file)
    return bool(watcher and watcher.failed(output))


def split(output: str) -> tuple[str, dict[str, Any] | None]:
    """(the tests' own output, what the plugin reported); None when it reported nothing that can be read."""
    own, mark, tail = output.rpartition(MARK)
    if not mark:
        return output, None
    try:
        report = json.loads(tail.strip() or "null")
    except ValueError:
        report = None
    return own.rstrip() + "\n", report if isinstance(report, dict) else None


def _named(wanted: str, name: str) -> bool:
    """Whether a `@calls` entry stands for this function: `total`, `Recipe.total` or its whole name."""
    symbol = name.split(":", 1)[-1]
    return wanted in (name, symbol) or symbol.endswith("." + wanted)


def _stated(refusal: contracts.Refusal, left: dict[str, Any]) -> bool:
    if refusal.what.isdigit():
        return left.get("status") == int(refusal.what)
    return refusal.what.split(".")[-1] in (left.get("bases") or [left.get("what")])


def _dunder(name: str) -> bool:
    last = name.rsplit(".", 1)[-1].rsplit(":", 1)[-1]
    return last.startswith("__") and last.endswith("__")


def breaches(report: dict[str, Any], found: stubs.Found) -> list[str]:
    """What the body of this function did, while the tests ran, that its contract lines do not state. [] for a
    function without contract lines: one designed before them is not held to any."""
    if not found.contract:
        return []
    out = []
    for by, to in report.get("calls") or []:
        if by != found.name or _dunder(to) or any(_named(w, to) for w in found.contract.calls):
            continue
        out.append(f"the body calls {to}, and no `@calls` line of {found.symbol} names it. Do without that call; if "
                   f"the body cannot be written without it, the signature is wrong: dispute it "
                   f"(skill `disputed-signature`)")
    for left in report.get("left") or []:
        if left.get("by") != found.name or any(_stated(r, left) for r in found.contract.refuses):
            continue
        what = left.get("what") or "an exception"
        status = f" (status {left['status']})" if left.get("status") else ""
        says = f': "{left["says"]}"' if left.get("says") else ""
        stated = ", ".join(f"`@refuses {r.what} when {r.when}`" for r in found.contract.refuses) or "none"
        out.append(f"{what}{status} leaves the body at line {left.get('line')} of {found.file}{says}, and no "
                   f"`@refuses` line of {found.symbol} states it (stated: {stated}). Refuse only as stated, and let "
                   f"no other exception out; if the case must be refused like this, the signature is wrong: dispute "
                   f"it (skill `disputed-signature`)")
    return out
