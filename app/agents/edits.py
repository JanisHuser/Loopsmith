"""Where the `old` text of an edit is in a file when it is not there letter for letter, and what the agent is told
when it is nowhere. Pure text, no I/O.

In 40 hours of the recipe manager's build 478 of 1291 edit_file calls missed ("`old` text not found"), and most
were followed by a read of the file and the same edit again. A quarter differed from the file only in whitespace:
every line of `old` indented less or more than in the file by the same amount (a method body written as if it stood
at the top level), or spaces at the line ends. Those are applied (`locate`): the file's own lines are replaced, and
`new` is shifted by the same indentation, so the code keeps its place. Some had been applied already, the model sent
the edit again after a later step failed: it is told so (`applied`), not sent to look for text that is gone. Whatever
else misses gets the closest part of the file, or all of a short one (`miss`).
"""
import difflib
import re

CLOSEST_LINES = 40
WHOLE_LINES = 80  # a file up to this long is shown whole on a miss: the next call would read it anyway
APPLIED_MIN = 2  # non-blank lines `new` needs before "it is in the file already" means anything


def _lead(line: str) -> str:
    return line[:len(line) - len(line.lstrip())]


def _shift(want: list[str], have: list[str]) -> tuple[str, str] | None:
    """How the file's lines `have` are indented compared with `want`: ("+", pad) when each has `pad` in front of
    what `want` has, ("-", pad) when each has that much less; None when the lines do not differ by one amount."""
    found: set[tuple[str, str]] = set()
    for w, h in zip(want, have, strict=True):
        if not w.strip():
            continue
        lw, lh = _lead(w), _lead(h)
        if lh.endswith(lw):
            found.add(("+", lh[:len(lh) - len(lw)]))
        elif lw.endswith(lh):
            found.add(("-", lw[:len(lw) - len(lh)]))
        else:
            return None
    return found.pop() if len(found) == 1 else None


def _shifted(new: str, sign: str, pad: str) -> str | None:
    """`new` indented like the file: every non-blank line gets `pad` in front, or loses it. None when a line has
    less indentation than it would lose: where it belongs is not clear then."""
    if not pad:
        return new
    out = []
    for line in new.split("\n"):
        if not line.strip():
            out.append(line)
        elif sign == "+":
            out.append(pad + line)
        elif line.startswith(pad):
            out.append(line[len(pad):])
        else:
            return None
    return "\n".join(out)


def _blocks(have: list[str], want: list[str]) -> list[int]:
    """Where the lines `want` are in `have` when the whitespace around every line is ignored (line indexes)."""
    bare = [ln.strip() for ln in want]
    if not any(bare):
        return []
    stripped = [ln.strip() for ln in have]
    return [i for i in range(len(have) - len(bare) + 1) if stripped[i:i + len(bare)] == bare]


def _spans(have: list[str], want: list[str]) -> list[tuple[int, int]]:
    """The line ranges of `have` that are `want` with the whitespace around every line ignored: line for line, or,
    when there is no such place, with blank lines ignored too (a blank line more or less between two statements)."""
    if hits := _blocks(have, want):
        return [(i, i + len(want)) for i in hits]
    at = [i for i, ln in enumerate(have) if ln.strip()]
    bare = [ln.strip() for ln in want if ln.strip()]
    if len(bare) < 2:
        return []
    full = [have[i].strip() for i in at]
    return [(at[j], at[j + len(bare) - 1] + 1) for j in range(len(at) - len(bare) + 1)
            if full[j:j + len(bare)] == bare]


def locate(text: str, old: str, new: str) -> tuple[int, int, str] | int:
    """Where `old` is in `text` apart from whitespace: (start, end, what to put there) for text[start:end], when its
    lines are there exactly once with the whitespace at their ends (and blank lines) ignored and one indentation
    added or taken away on every line. Otherwise how many places its lines match with all whitespace ignored (0:
    none; one that differs by more than one indentation counts as none)."""
    want = old.strip("\n").split("\n")
    keep = text.splitlines(keepends=True)
    have = [ln.rstrip("\r\n") for ln in keep]
    spans = _spans(have, want)
    if len(spans) != 1:
        return len(spans)
    i, j = spans[0]
    block = keep[i:j]
    shift = _shift([ln for ln in want if ln.strip()], [ln for ln in have[i:j] if ln.strip()])
    put = _shifted(new, *shift) if shift else None
    if put is None:
        return 0
    start = sum(len(ln) for ln in keep[:i])
    end = start + sum(len(ln) for ln in block)
    if not old.endswith("\n"):  # the line end after the last line was not part of `old`: it stays
        end -= len(block[-1]) - len(block[-1].rstrip("\r\n"))
    lead = len(old) - len(old.lstrip("\n"))  # line ends in front of `old` that the match left out
    return start, end, put[min(lead, len(put) - len(put.lstrip("\n"))):]


def applied(text: str, old: str, new: str) -> tuple[int, int] | None:
    """The lines (first, last; counted from 1) where the file has `new` already, although `old` is not in it: the
    edit was applied before. None when it has not, or `new` is too little to tell."""
    want = [ln for ln in new.strip("\n").split("\n")]
    if sum(1 for ln in want if ln.strip()) < APPLIED_MIN or new.strip() == old.strip():
        return None
    hits = _blocks(text.splitlines(), want)
    return (hits[0] + 1, hits[0] + len(want)) if len(hits) == 1 else None


def _numbered(have: list[str], lo: int, hi: int) -> str:
    return "\n".join(f"{i + 1:5}| {have[i]}" for i in range(lo, hi))


def closest(text: str, old: str) -> str:
    """The part of the file most like `old`, numbered, so the agent can copy the snippet without reading the file
    again; all of a file of up to WHOLE_LINES lines."""
    want = [ln.strip() for ln in old.strip("\n").splitlines()]
    have = text.splitlines()
    if have and len(have) <= WHOLE_LINES:
        return (f" The whole file as it is now ({len(have)} lines):\n{_numbered(have, 0, len(have))}\n"
                f"Copy `old` from these lines exactly (without the line numbers).")
    first = next((ln for ln in want if ln), "")
    if not first or not have:
        return " Re-read the file and copy the snippet exactly."
    stripped = [ln.strip() for ln in have]
    near = set(difflib.get_close_matches(first, stripped, n=5, cutoff=0.5))
    starts = [i for i, ln in enumerate(stripped) if ln in near][:20]
    if not starts:
        return " Re-read the file and copy the snippet exactly."
    target = "\n".join(want)

    def score(i: int) -> float:
        return difflib.SequenceMatcher(None, target, "\n".join(stripped[i:i + len(want)])).ratio()
    best = max(starts, key=score)
    lo = max(0, best - 2)
    hi = min(len(have), best + len(want) + 2, lo + CLOSEST_LINES)
    return (f" The closest part of the file is lines {lo + 1}-{hi} (as it is now):\n{_numbered(have, lo, hi)}\n"
            f"Copy `old` from these lines exactly (without the line numbers).")


_NUMBER = re.compile(r"^ {0,6}\d+\|(?: |$)")  # the line number read_file puts in front of a line


def unnumbered(snippet: str) -> str | None:
    """`snippet` without read_file's line numbers when every line of it that says anything carries one (a small
    model copies "   75|     x = 1" out of its read as the text to replace); None when it is ordinary text."""
    lines = snippet.split("\n")
    said = [ln for ln in lines if ln.strip()]
    if not said or not all(_NUMBER.match(ln) for ln in said):
        return None
    return "\n".join(_NUMBER.sub("", ln, count=1) if ln.strip() else ln for ln in lines)


def miss(text: str, old: str, new: str, places: int = 0) -> str:
    """What the agent is told when `old` is not in the file. places: how many parts of the file its lines match with
    whitespace ignored (locate)."""
    if places > 1:
        return (f"error: `old` text not found as written, and with the indentation ignored it matches {places} "
                f"places. Include more of the surrounding lines so that it is one place.")
    if (at := applied(text, old, new)) is not None:
        return (f"error: `old` text not found: the file has `new` already (lines {at[0]}-{at[1]}), so this edit is "
                f"applied. Do not send it again; go on with your next step.")
    return "error: `old` text not found." + closest(text, old)
