"""The project's decisions: what the user decided, what an agent assumed and what was corrected, each with its time and
who said it. Every agent can read them (.loopsmith/DECISIONS.md)."""
import time


def log(p: dict, kind: str, text: str, by: str = "loopsmith", ref: str = "") -> dict:
    """kind: decision, assumption, clarification."""
    entry = {"t": round(time.time(), 1), "kind": kind, "by": by, "text": text[:2000], "ref": ref}
    p.setdefault("decisions", []).append(entry)
    return entry


def markdown(p: dict) -> str:
    rows = [f"- {time.strftime('%Y-%m-%d %H:%M', time.localtime(d['t']))} · {d['kind']} · {d['by']}: {d['text']}"
            for d in p.get("decisions") or []]
    return "\n".join([f"# Decisions: {p['name']}", "", *rows]) + "\n"
