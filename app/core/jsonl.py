"""Read append-only JSONL logs (events, usage, tools) that may hold damaged lines.

When the machine loses power during an append, the file can end in NUL bytes or half a line; the next append continues
on that same line. One such line must not make the whole log unreadable: NULs are dropped, so a record written after
them is kept, and a line that still is no JSON object is skipped."""
import json


def parse(data: bytes) -> list[dict]:
    """The records in `data`, one per line, without the damaged lines."""
    out = []
    for raw in data.split(b"\n"):
        line = raw.replace(b"\0", b"").strip()
        if not line:
            continue
        try:
            row = json.loads(line.decode("utf-8", "replace"))
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def read(path) -> list[dict]:
    """The records in the file at `path` (none when it does not exist)."""
    return parse(path.read_bytes()) if path.exists() else []
