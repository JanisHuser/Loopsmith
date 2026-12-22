"""Lists as models write them, and the handles of stories (US-3). The stories and requirements themselves come from
their files (project/filed.py)."""
import re
from typing import Any

_NOTHING = re.compile(r"[-–—.]*|n/?a|none|nothing|null", re.I)


def lines(v: Any) -> list[str]:
    """One entry per item; models sometimes send one bulleted text block, or a placeholder for nothing."""
    out = []
    for item in v if isinstance(v, list) else [v or ""]:
        for line in str(item or "").splitlines():
            line = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", line).strip()
            if line and not _NOTHING.fullmatch(line):
                out.append(line)
    return out


def ids(v: Any) -> list[str]:
    """'REQ-1, REQ-2' / ['REQ-1'] -> ['REQ-1', 'REQ-2']"""
    items = v if isinstance(v, list) else re.split(r"[,\s]+", str(v or ""))
    return [str(x).strip() for x in items if str(x).strip()]


def next_id(items: list[dict], prefix: str) -> str:
    nums = [int(m.group(1)) for x in items if (m := re.fullmatch(rf"{prefix}-(\d+)", str(x.get("id"))))]
    return f"{prefix}-{max(nums, default=0) + 1}"
