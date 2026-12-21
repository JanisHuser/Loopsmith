"""Stable criterion ids: REQ-1.3 is the third criterion REQ-1 ever had, whatever happens to the others.

A requirement keeps `acceptance_criteria` (a list of texts, as every reader has it) and next to it `criteria_ids`, one
per text, and `criteria_next`, the highest number it ever gave. When its criteria are set again, a text it had keeps
its id, a changed or new one gets the next number, and a number is never given twice: a changed criterion is a new
criterion, so a verdict on the old one never counts for it.
"""
import re

_ID = re.compile(r"^(.+)\.(\d+)$")


def _number(cid: str) -> int:
    m = _ID.match(cid or "")
    return int(m.group(2)) if m else 0


def ids(r: dict) -> list[str]:
    """The ids of the requirement's criteria, in their order. A requirement from before the ids (or one whose stored
    ids do not fit its criteria any more) numbers them by position."""
    texts, stored = r.get("acceptance_criteria") or [], r.get("criteria_ids") or []
    if len(stored) == len(texts) and all(_number(c) for c in stored):
        return [f"{r['id']}.{_number(c)}" for c in stored]  # the requirement's own id may have changed
    return [f"{r['id']}.{i}" for i in range(1, len(texts) + 1)]


def stamp(r: dict, prev: dict | None = None) -> dict:
    """Give `r`'s criteria their ids, against what the requirement was before (`prev`). Changes r; returns it."""
    old: dict[str, list[int]] = {}  # text -> its numbers (the same text twice: two criteria)
    last = 0
    if prev:
        for text, cid in zip(prev.get("acceptance_criteria") or [], ids(prev), strict=True):
            old.setdefault(text, []).append(_number(cid))
        last = max([int(prev.get("criteria_next") or 0), *(n for ns in old.values() for n in ns)])
    numbers = []
    for text in r.get("acceptance_criteria") or []:
        if old.get(text):
            numbers.append(old[text].pop(0))
        else:  # new or changed
            last += 1
            numbers.append(last)
    r["criteria_ids"] = [f"{r['id']}.{n}" for n in numbers]
    r["criteria_next"] = max([last, *numbers, 0])
    return r


def of(p: dict) -> dict[str, str]:
    """Every criterion of the project: id -> text."""
    return {cid: text for r in p.get("requirements") or []
            for cid, text in zip(ids(r), r.get("acceptance_criteria") or [], strict=True)}


def requirement(cid: str) -> str:
    """The requirement a criterion id belongs to: REQ-1.3 -> REQ-1."""
    m = _ID.match(cid)
    return m.group(1) if m else cid
