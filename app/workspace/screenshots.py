"""Screenshots of the running app, taken in the Run phase right after the app is ready.

Best effort: a web app (run.start plus a URL we can find) is opened in headless Chromium, through Playwright when it
is installed and the chromium binary otherwise, inside the same shell (the sandbox when sandboxes are on) that runs
the app. Anything missing or failing just means no screenshot; it never fails the Run phase or the loop.

Screenshots live in the project's data folder (data/projects/<id>/screenshots/), not in the repo.
"""
import base64
import re
import shlex
import time
import uuid
from pathlib import Path

from . import phases
from ..core import store

DIR = "screenshots"
KEEP = 30  # newest screenshots kept per project
NAME_RE = re.compile(r"shot-[0-9a-z-]+\.png")
BEGIN, END, NONE = f"{phases.MARK}SHOT", f"{phases.MARK}SHOTEND", f"{phases.MARK}NOSHOT"

_URL_RE = re.compile(r"https?://[^\s'\"`]+")
_HOST_RE = re.compile(r"\b(?:localhost|127\.0\.0\.1|0\.0\.0\.0):(\d{2,5})\b")
_PORT_RE = re.compile(r"(?:--port[ =]|-p |\bPORT=)(\d{2,5})\b")

_BROWSERS = ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable",
             "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
             "/Applications/Chromium.app/Contents/MacOS/Chromium")

_PLAYWRIGHT = """import sys
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b = p.chromium.launch(args=["--no-sandbox"])
    page = b.new_page(viewport={"width": 1280, "height": 800})
    page.goto(sys.argv[1], wait_until="networkidle", timeout=20000)
    page.screenshot(path=sys.argv[2])
    b.close()
"""


def guess_url(run: dict) -> str:
    """Where a web app will listen, from the plan's run commands (ready first: it usually curls the app)."""
    for key in ("ready", "smoke", "start"):
        cmd = run.get(key) or ""
        if m := _URL_RE.search(cmd):
            u = m.group(0).replace("0.0.0.0", "localhost")
            # a health/readiness endpoint is not a page: open the site root instead
            return re.sub(r"(://[^/]+)(/[^?#]*)?/(health\w*|ready\w*|status|ping|alive)/?$", r"\1/", u)
        if m := _HOST_RE.search(cmd):
            return f"http://localhost:{m.group(1)}/"
    if m := _PORT_RE.search(run.get("start") or ""):
        return f"http://localhost:{m.group(1)}/"
    return ""


def shell(url: str) -> str:
    """Shell snippet: screenshot `url`, print it base64 between markers (or a NOSHOT line with the reason)."""
    f = f"/tmp/loopsmith-shot-{uuid.uuid4().hex[:8]}.png"
    browsers = " ".join(shlex.quote(b) for b in _BROWSERS)
    return f"""U={shlex.quote(url)}; F={f}
T=; command -v timeout >/dev/null 2>&1 && T="timeout 45"
why="no headless browser (Playwright or Chromium) in this environment"
if command -v python3 >/dev/null 2>&1 && python3 -c 'import playwright' >/dev/null 2>&1; then
  $T python3 -c {shlex.quote(_PLAYWRIGHT)} "$U" "$F" >/dev/null 2>&1 || why="Playwright could not open $U"
fi
if [ ! -s "$F" ]; then
  for b in {browsers}; do
    if command -v "$b" >/dev/null 2>&1 || [ -x "$b" ]; then
      $T "$b" --headless=new --no-sandbox --disable-gpu --disable-dev-shm-usage --hide-scrollbars \\
        --window-size=1280,800 --virtual-time-budget=3000 --screenshot="$F" "$U" >/dev/null 2>&1 \\
        || why="Chromium could not open $U"
      break
    fi
  done
fi
if [ -s "$F" ]; then echo '{BEGIN}'; base64 < "$F" | tr -d '\\n'; echo; echo '{END}'
else echo "{NONE} $why"; fi
rm -f "$F"
"""


def extract(text: str) -> tuple[bytes | None, str]:
    """(PNG bytes, "") from the snippet's output, or (None, why there is none)."""
    if BEGIN in text and END in text:
        raw = text.split(BEGIN, 1)[1].split(END, 1)[0].strip()
        try:
            data = base64.b64decode(raw, validate=True)
        except ValueError:
            return None, "the screenshot output was garbled"
        if data.startswith(b"\x89PNG"):
            return data, ""
        return None, "the browser wrote no PNG"
    m = re.search(rf"{NONE} (.*)", text)
    return None, (m.group(1).strip() if m else "no screenshot output")


def folder(pid: str) -> Path:
    return store.project_dir(pid) / DIR


def save(pid: str, data: bytes) -> str:
    """Store a PNG, prune old ones, return its name."""
    d = folder(pid)
    d.mkdir(parents=True, exist_ok=True)
    ns = time.time_ns()  # names sort by time, so pruning drops the oldest
    name = f"shot-{time.strftime('%Y%m%d-%H%M%S', time.localtime(ns / 1e9))}-{ns % 10**9:09d}.png"
    (d / name).write_bytes(data)
    for old in sorted(d.glob("shot-*.png"))[:-KEEP]:
        old.unlink(missing_ok=True)
    return name


def path(pid: str, name: str) -> Path:
    """A stored screenshot; FileNotFoundError for unknown or malformed names."""
    if not NAME_RE.fullmatch(name):
        raise FileNotFoundError(name)
    f = folder(pid) / name
    if not f.is_file():
        raise FileNotFoundError(name)
    return f


def run_app(pid: str, ws: Path, run: dict | None, ready_timeout: int, smoke_timeout: int,
            setup: str = "") -> tuple[dict, str]:
    """phases.run_app, plus a screenshot of a web app once it is ready. Returns (run result, screenshot name or "").
    The result carries `screenshot_note` when a web app got no screenshot."""
    run = run or {}
    url = guess_url(run) if (run.get("start") or "").strip() else ""
    res = phases.run_app(ws, run, ready_timeout, smoke_timeout, after_ready=shell(url) if url else "", setup=setup)
    out = res.pop("after_ready", "")
    if not url or res.get("skipped"):
        return res, ""
    try:
        data, why = extract(out)
        if data:
            return res, save(pid, data)
        res["screenshot_note"] = why if out else "the app was not ready, so no screenshot"
    except Exception as e:  # a screenshot must never fail the Run phase
        res["screenshot_note"] = f"screenshot failed: {e}"
    return res, ""
