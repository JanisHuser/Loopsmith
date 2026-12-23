"""The Test and Run phases. They are deliberately separate:

  run_tests  runs the project's own test suite (plus coverage). It never starts the app.
  run_app    starts the app in the background, waits until it is ready, runs one smoke command, collects the
             log and ALWAYS stops it again. It never counts as a test.

Both run through shell.run_shell, so they execute in the project's sandbox container when sandboxes are on.
"""
import json
import re
import shlex
import uuid
from pathlib import Path

from . import deps
from .playbooks import PROVISION_NOTE
from .shell import run_shell

MARK = "@@LOOPSMITH@@"
SETUP_TIMEOUT = 900


def _tmp() -> str:
    return f"/tmp/loopsmith-{uuid.uuid4().hex[:8]}"


def _coverage_wrap(cmd: str, tmp: str) -> tuple[str, str | None]:
    """Add coverage collection to a pytest or node test command. Returns (command, kind). Coverage's data file goes
    to `tmp` with the report: in the workspace, .coverage was committed with the product."""
    c = cmd.strip()
    if re.match(r"^(python3?\s+-m\s+)?pytest\b", c):
        rc = ".loopsmith/quality/coveragerc"
        return (f"COVERAGE_FILE={tmp}/.coverage {c} --cov=. --cov-config={rc} --cov-report=json:{tmp}/cov.json "
                f"-p no:cacheprovider", "py")
    if re.match(r"^(npm\s+(run\s+)?test|npx\s+|node\s+--test|vitest|jest)", c):
        return (f"c8 --reporter=json-summary --report-dir={tmp} --exclude='.loopsmith/**' --exclude='**/*.test.*' "
                f"--exclude='test/**' --exclude='tests/**' {c}", "js")
    return c, None


def run_tests(ws: Path, plan: dict | None, target: str = "", timeout: int = 900, coverage: bool = False) -> dict:
    """Run the project's unit/integration tests (not the locked acceptance checks)."""
    cmd = (((plan or {}).get("test") or {}).get("command") or "").strip()
    if not cmd:
        return {"skipped": True, "passed": None, "command": "", "output": "no test command in the plan"}
    nowhere = no_such_place(cmd, ws)
    if target.strip() not in ("", cmd, "pytest"):  # agents also pass the command itself: that is the whole suite
        cmd = targeted(cmd, target, ws)
    installed = deps.failure(deps.install(ws))  # the project's declared dependencies, in this sandbox
    tmp, kind = _tmp(), None
    full = cmd
    if coverage and not target:
        wrapped, kind = _coverage_wrap(cmd, tmp)
        tool = {"py": "python3 -c 'import pytest_cov'", "js": "command -v c8"}.get(kind or "")
        if kind:
            full = (f"mkdir -p {tmp}; if {tool} >/dev/null 2>&1; then {wrapped}; else echo '{MARK}NOCOV'; {cmd}; fi")
    script = (f"{full}\ncode=$?\necho '{MARK}COV'\ncat {tmp}/cov.json {tmp}/coverage-summary.json 2>/dev/null\n"
              f"rm -rf {tmp}\nexit $code")
    code, out = run_shell(script, ws, timeout)
    body, _, cov_raw = out.partition(f"{MARK}COV")
    installed += nowhere if code else ""
    res = {"skipped": False, "passed": code == 0, "exit": code, "command": cmd,
           "output": installed + digest(body, 6000),
           "coverage": None, "coverage_tool": None}
    if kind:
        if f"{MARK}NOCOV" in body:
            res["coverage_tool"] = "missing"
            res["output"] = installed + digest(body.replace(f"{MARK}NOCOV\n", ""), 6000)
        else:
            res["coverage_tool"] = "ok"
            res["coverage"] = _parse_coverage(cov_raw)
    return res


_PYTEST_PATHS = re.compile(r"\bpytest\b(.*)$")


def no_such_place(cmd: str, ws: Path) -> str:
    """What a failing test run is told when the plan's pytest command names a place the project does not have, ''
    when it has them all. (An 8B wrote `tests.py` beside a test command that runs `tests`, and read "file or
    directory not found: tests" six times.)"""
    m = _PYTEST_PATHS.search(cmd)
    words = [w for w in (m.group(1).split() if m else []) if not w.startswith("-") and "=" not in w]
    gone = [w for w in words if not (ws / w.split("::")[0]).exists()]
    if not gone:
        return ""
    return (f"[The project's tests are run with `{cmd}`, and there is no {', '.join(gone)} in the project. Only tests "
            f"there count: write your tests as files in {gone[0]} "
            f"(write_file creates a folder with its first file), and move there what you wrote elsewhere.]\n")


def targeted(cmd: str, target: str, ws: Path) -> str:
    """The test command for `target` only: paths the command ends with (`pytest -q tests`) give way to the target,
    so only it runs; a command without them (`npm test`) gets the target appended."""
    words = cmd.split(" ")
    while len(words) > 1 and words[-1] and not words[-1].startswith("-") and (ws / words[-1]).exists():
        words.pop()
    return f"{' '.join(words).rstrip()} {target}"


def _parse_coverage(raw: str) -> float | None:
    raw = raw.strip()
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    if "totals" in data:  # coverage.py
        return _percent((data["totals"] or {}).get("percent_covered", 0.0))
    if "total" in data:  # c8/istanbul json-summary; "pct" is "Unknown" when no lines were instrumented
        return _percent(((data["total"] or {}).get("lines") or {}).get("pct"))
    return None


def _percent(v: object) -> float | None:
    """A rounded percentage, or None when the tool reported something that is not a number."""
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        return None
    try:
        return round(float(v), 1)
    except ValueError:
        return None


# Prints the pids that listen on TCP port argv[1] (Linux /proc; the sandbox image has no fuser/lsof/ss).
HOLDERS_PY = r"""
import os, sys
port, inodes = int(sys.argv[1]), set()
for name in ("/proc/net/tcp", "/proc/net/tcp6"):
    try:
        rows = open(name).read().splitlines()[1:]
    except OSError:
        continue
    for row in rows:
        f = row.split()
        if len(f) > 9 and f[3] == "0A" and int(f[1].rsplit(":", 1)[1], 16) == port:
            inodes.add("socket:[" + f[9] + "]")
for pid in os.listdir("/proc"):
    if not pid.isdigit() or int(pid) == os.getpid():
        continue
    try:
        fds = os.listdir("/proc/" + pid + "/fd")
    except OSError:
        continue
    for fd in fds:
        try:
            if os.readlink("/proc/" + pid + "/fd/" + fd) in inodes:
                print(pid)
                break
        except OSError:
            pass
"""

RUN_SCRIPT = r"""
START={start}; READY={ready}; SMOKE={smoke}; RT={rt}; ST={st}; LOG={log}; AFTER={after}
PORTS={ports}; FREE={free}; HOLDERS={holders}; SETUP={setup}; NOTE={note}
stage() {{ echo "{mark}STAGE $1 $2"; }}
finish() {{
  if [ -n "$PID" ]; then
    kill -TERM -- -"$PID" 2>/dev/null; pkill -TERM -P "$PID" 2>/dev/null; kill -TERM "$PID" 2>/dev/null; sleep 1
    kill -KILL -- -"$PID" 2>/dev/null; pkill -KILL -P "$PID" 2>/dev/null; kill -KILL "$PID" 2>/dev/null
  fi
  echo "{mark}LOG"; tail -c 6000 "$LOG" 2>/dev/null; rm -f "$LOG" "$LOG.setup"
  if [ -f "$NOTE" ]; then echo "{mark}PROVISION"; cat "$NOTE"; fi
}}
trap finish EXIT
PID=
busy() {{ (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }}
if [ -n "$SETUP" ]; then
  bash -c "$SETUP" >"$LOG.setup" 2>&1 </dev/null; c=$?
  if [ "$c" != 0 ]; then tail -c 4000 "$LOG.setup" >"$LOG"; stage setup "$c"; exit 2; fi
fi
if [ -n "$START" ]; then
  for port in $PORTS; do
    busy "$port" || continue
    if [ "$FREE" = 1 ]; then
      for k in $(python3 -c "$HOLDERS" "$port" 2>/dev/null); do kill -KILL "$k" 2>/dev/null; done
      for i in 1 2 3 4 5; do busy "$port" || break; sleep 1; done
    fi
    if busy "$port"; then echo "{mark}BUSY $port"; stage port 1; exit 6; fi
    echo "{mark}FREED $port"
  done
  if command -v setsid >/dev/null 2>&1; then setsid bash -c "$START" >"$LOG" 2>&1 </dev/null &
  else bash -c "$START" >"$LOG" 2>&1 </dev/null & fi
  PID=$!
  ok=0
  for i in $(seq 1 "$RT"); do
    if ! kill -0 "$PID" 2>/dev/null; then wait "$PID"; stage start "$?"; exit 3; fi
    if [ -z "$READY" ]; then [ "$i" -ge 3 ] && {{ ok=1; break; }}
    elif bash -c "$READY" >/dev/null 2>&1; then ok=1; break; fi
    sleep 1
  done
  if [ "$ok" != 1 ]; then stage ready 124; exit 4; fi
  stage ready 0
  if [ -n "$AFTER" ]; then echo "{mark}AFTER"; bash -c "$AFTER" 2>&1; echo "{mark}AFTEREND"; fi
fi
if [ -n "$SMOKE" ]; then
  echo "{mark}SMOKE"
  if command -v timeout >/dev/null 2>&1; then timeout "$ST" bash -c "$SMOKE" 2>&1; c=$?
  else bash -c "$SMOKE" 2>&1; c=$?; fi
  echo
  stage smoke "$c"
  [ "$c" = 0 ] || exit 5
fi
stage ok 0
"""


_PORT = re.compile(r"(?:--port[= ]|\s-p\s*|\bPORT=|(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1?\]):)(\d{2,5})\b")


def ports(run: dict) -> list[int]:
    """The TCP ports the run commands name (--port 8000, -p 3000, PORT=5000, localhost:8000/...)."""
    found = (int(m) for k in ("start", "ready", "smoke") for m in _PORT.findall(run.get(k) or ""))
    return list(dict.fromkeys(n for n in found if 0 < n < 65536))


def _sandboxed(ws: Path) -> bool:
    from . import sandbox
    return bool(sandbox.pid_for(ws) and sandbox.enabled())


def run_app(ws: Path, run: dict | None, ready_timeout: int = 60, smoke_timeout: int = 60,
            after_ready: str = "", free_ports: bool | None = None, setup: str = "",
            setup_timeout: int = SETUP_TIMEOUT) -> dict:
    """start (background) -> wait for ready -> smoke -> always stop. Returns where it got and the logs.
    `after_ready` is a shell snippet run once the started app is ready (e.g. a screenshot); its output comes back
    as `after_ready` in the result. It never changes whether the run passed.
    Before the start, a port the run commands name must be free: a server left running by an earlier command would
    otherwise answer instead of the app, or make it exit with "address already in use". free_ports (default: when
    the commands run in the project's sandbox, where every process is the project's) stops whatever holds it;
    otherwise the run fails at stage "port" and says so.
    `setup` (the plan's idempotent setup command) runs first, in the same sandbox: the run gate's sandbox is not the
    one the tests ran in, so what setup installs must be there too. When the app does not run and the sandbox's
    playbooks failed when it was created (sandbox.PROVISION_NOTE), the result says so."""
    run = run or {}
    setup = "; ".join(x for x in (deps.command(ws), setup.strip()) if x)  # a fresh sandbox: the declared ones too
    start, ready, smoke = (run.get(k, "").strip() for k in ("start", "ready", "smoke"))
    if not start and not smoke:
        return {"skipped": True, "passed": None, "stage": "skipped", "output": "", "log": "",
                "detail": "no run.start or run.smoke command in the plan"}
    script = RUN_SCRIPT.format(start=shlex.quote(start), ready=shlex.quote(ready), smoke=shlex.quote(smoke),
                               rt=int(ready_timeout), st=int(smoke_timeout), log=shlex.quote(_tmp() + ".log"),
                               after=shlex.quote(after_ready if start else ""), mark=MARK,
                               ports=shlex.quote(" ".join(map(str, ports(run)))),
                               free=int(_sandboxed(ws) if free_ports is None else free_ports),
                               holders=shlex.quote(HOLDERS_PY), setup=shlex.quote(setup.strip()),
                               note=shlex.quote(PROVISION_NOTE))
    code, out = run_shell(script, ws, ready_timeout + smoke_timeout + (90 if after_ready else 30)
                          + (setup_timeout if setup.strip() else 0))
    extra = ""
    if f"{MARK}AFTER\n" in out:
        head, _, rest = out.partition(f"{MARK}AFTER\n")
        extra, _, tail = rest.partition(f"{MARK}AFTEREND")
        out = head + tail
    stages = re.findall(rf"{MARK}STAGE (\w+) (-?\d+)", out)
    out, _, provision_note = out.partition(f"{MARK}PROVISION\n")
    main, _, log = out.partition(f"{MARK}LOG")
    smoke_out = main.split(f"{MARK}SMOKE", 1)[1] if f"{MARK}SMOKE" in main else ""
    smoke_out = re.sub(rf"{MARK}STAGE .*\n?", "", smoke_out).strip()
    busy = next(iter(re.findall(rf"{MARK}BUSY (\d+)", out)), "")
    freed = [int(x) for x in re.findall(rf"{MARK}FREED (\d+)", out)]
    last = stages[-1] if stages else ("start", str(code))
    passed = code == 0 and last[0] == "ok"
    failed_at = "ok" if passed else last[0] if last[1] != "0" else "start"
    detail = {"ok": "started, ready, smoke passed" if start else "smoke passed",
              "start": f"the app exited during start-up (exit {last[1]})",
              "ready": f"not ready within {ready_timeout}s (`{ready or 'process alive'}`)",
              "smoke": f"smoke command failed (exit {last[1]})",
              "setup": f"the plan's setup command failed (exit {last[1]}) before the start",
              "port": f"port {busy} was already in use before the app started (another process holds it, e.g. a "
                      f"server an earlier command left running): stop that process, then run again"
              }.get(failed_at, f"run failed (exit {code})")
    log = log.strip()
    if freed:
        held = ", ".join(map(str, freed))
        log = f"[port(s) {held} were held by a leftover process; it was stopped before the start]\n{log}"
    if provision_note.strip() and not passed:
        detail += "; this sandbox's playbooks failed when it was created, so what they install may be missing"
        log += ("\n[sandbox: " + provision_note.strip()[-1500:] + "\nfix ansible/*.yml: the app runs in a fresh "
                "sandbox with base + prod only]")
    res = {"skipped": False, "passed": passed, "stage": failed_at, "detail": detail, "exit": code,
           "output": smoke_out[-4000:], "log": log[-6000:],
           "commands": {"start": start, "ready": ready, "smoke": smoke}}
    if freed:
        res["freed_ports"] = freed
    if after_ready:
        res["after_ready"] = extra
    return res


MISSING = (re.compile(r"ModuleNotFoundError: No module named '([\w.]+)'"),  # Python
           re.compile(r"Cannot find (?:module|package) '([^'./][^']*)'"))  # Node (not a relative path)


def _planned(plan: dict | None) -> dict[str, str]:
    """The module each file of the plan's layout is imported as (`calc.py` → calc, `src/app/x.py` → app and src)."""
    out: dict[str, str] = {}
    for path in ((plan or {}).get("structure") or {}).get("layout") or []:
        parts = [x for x in str(path).strip().removeprefix("./").split("/") if x]
        for name in parts[:1] + (parts[1:2] if parts[:1] == ["src"] else []):
            out.setdefault(name.split(".")[0], str(path))
    return out


def _own(ws: Path) -> set[str]:
    return {f.stem for d in (ws, ws / "src") if d.is_dir() for f in d.iterdir()}


def _not_found(output: str) -> list[str]:
    return list(dict.fromkeys(m for rx in MISSING for m in rx.findall(output or "")))


def missing_modules(output: str, ws: Path, plan: dict | None = None) -> list[str]:
    """Packages the output says are not installed, in order, once each. Not the project's own modules, written or
    planned: those are a wrong path, a wrong import or a file to write, which no installation fixes."""
    own = _own(ws) | set(_planned(plan))
    return [m for m in _not_found(output) if m.split(".")[0] not in own]


def unwritten(output: str, ws: Path, plan: dict | None) -> list[str]:
    """Files of the plan's layout the output misses as modules and nobody wrote yet. The 8B's skeleton test imported
    `calc`, the plan's `calc.py` did not exist, and told to install `calc` it rewrote requirements.txt for ten
    minutes."""
    planned, own = _planned(plan), _own(ws)
    tops = dict.fromkeys(m.split(".")[0] for m in _not_found(output))
    return [planned[m] for m in tops if m in planned and m not in own]


_WARNINGS = re.compile(r"^=+ warnings summary =+\n.*?(?=^=+ |\Z)", re.M | re.S)


_SECTION = re.compile(r"^=+ (FAILURES|ERRORS) =+$\n(.*?)(?=^=+ |\Z)", re.M | re.S)
_TEST = re.compile(r"^_{3,} (.+?) _{3,}$", re.M)
_WHERE = re.compile(r"^\S+\.py:\d+: ")
_SUMMARY = re.compile(r"^=+ short test summary info =+$.*", re.M | re.S)
_TOTALS = re.compile(r"^=+ .*\b(?:failed|passed|error|errors|no tests ran)\b.* =+$", re.M)
KEY_LINES = 12  # E lines kept of one failing test


def without_warnings(output: str) -> str:
    """Test output without pytest's warnings summary: dozens of deprecation warnings at the end push the failing
    assertion out of the tail a worker is shown (the recipe manager's `assert os.path.exists('docs')`)."""
    return _WARNINGS.sub("(pytest's warnings summary left out)\n", output)


_SESSION = re.compile(r"^=+ test session starts =+$", re.M)
_HEADER = re.compile(r"^(?:platform \S+ -- Python|cachedir: |rootdir: |configfile: |plugins: |asyncio: mode=).*\n",
                     re.M)
# pytest's and Python's own frames on the way to a test file that does not import: the error is below them
_INTERNAL = re.compile(r"^(?:\S*/site-packages/(?:_pytest|pluggy)/\S+|<frozen importlib\.\w+>"
                       r"|\S*/python\d[\d.]*/(?:importlib/__init__|ast)\.py):\d+: in .*\n(?:[ \t]+.*\n){0,2}", re.M)


def quiet(output: str) -> str:
    """pytest's output without what says nothing about the failure: a plugin's warning before the session starts,
    the session's header (platform, plugins, ...) and pytest's own frames above a collection error. Every result the
    recipe manager's workers got began with 1100 characters of those; where the test file did not import, the
    error itself came last, after ten frames of importlib."""
    start = _SESSION.search(output)
    before = output[:start.start()] if start else ""
    if before and "Warning" in before and not re.search(r"Error|Traceback", before):
        output = output[start.start():] if start else output
    return _INTERNAL.sub("", _HEADER.sub("", output))


def _key_lines(lines: list[str]) -> list[str]:
    """Of one failing test's traceback: the test's own failing line and the innermost one (>), what pytest says (E),
    and the place it failed (the last file.py:N:); its last lines when it has none of those."""
    fail = [ln for ln in lines if ln.startswith(">")]
    errs = [ln for ln in lines if ln.startswith("E ")][:KEY_LINES]
    where = [ln for ln in lines if _WHERE.match(ln)][-1:]
    return [*dict.fromkeys(fail[:1] + fail[-1:]), *errs, *where] or lines[-8:]


def _failures(text: str) -> list[str]:
    """Each failing test of pytest's output, shortened to what says why: its name, the line that failed (>), what
    pytest says about it (E) and where (file.py:N:); a block without those (a crash) keeps its last lines."""
    out = []
    for section in _SECTION.finditer(text):
        body = section.group(2)
        heads = list(_TEST.finditer(body))
        for i, head in enumerate(heads):
            lines = body[head.end(): heads[i + 1].start() if i + 1 < len(heads) else len(body)].strip("\n").split("\n")
            key = [ln[:300] for ln in _key_lines(lines)]
            out.append("\n".join([f"___ {head.group(1)} ___", *key]))
    return out


def digest(output: str, limit: int) -> str:
    """At most `limit` characters of test output that still say what failed. Short output stays as it is (without
    pytest's warnings). Longer pytest output becomes each failing test's key lines (_failures) and pytest's own
    summary, as many tests as fit; other output keeps its start and its end. A plain tail, as it was, cut off the
    failing assertion whenever the failures were long or warnings followed them."""
    text = quiet(without_warnings(output))
    if len(text) <= limit:
        return text
    tests = _failures(text)
    summary = m.group(0).strip() if (m := _SUMMARY.search(text)) else ""
    if not summary and (found := _TOTALS.findall(text)):
        summary = found[-1]
    if not tests and not summary:
        start = limit // 3
        return f"{text[:start]}\n[... {len(text) - limit} characters left out ...]\n{text[-(limit - start - 60):]}"
    if len(summary) > limit // 2:  # many failures: the first lines and pytest's totals
        totals: str = (_TOTALS.findall(summary) or [""])[-1]
        first = summary[: limit // 2 - len(totals) - 40].rsplit("\n", 1)[0]
        hidden = summary.count("\n") - first.count("\n") - 1
        summary = f"{first}\n[... {hidden} more lines ...]\n{totals}"
    kept: list[str] = []
    room = limit - len(summary) - 120
    for block in tests:
        if len(block) + 1 > room:
            if not kept:  # the first one at least, shortened
                kept.append(block[: max(room - 4, 0)] + " ...")
            break
        kept.append(block)
        room -= len(block) + 1
    left = len(tests) - len(kept)
    note = [f"[{left} more failing test{'s' if left != 1 else ''} left out]"] if left else []
    return "\n".join(["(the failing tests, shortened)", *kept, *note, summary])


def smoke_not_blocking(run: dict) -> dict:
    """During features the app must start and get ready; the smoke test exercises the main feature path, which only
    exists once the features are done. A failing smoke is reported to QA but does not block the feature; the
    hardening loop enforces it."""
    if run.get("stage") != "smoke" or run.get("passed"):
        return run
    return {**run, "passed": True, "smoke_failed": True,
            "detail": f"{run['detail']} (not blocking during features: the smoke test needs later features)"}


def summary(kind: str, r: dict | None) -> str:
    """One readable block for prompts and the UI."""
    if not r:
        return f"{kind}: not run"
    if r.get("skipped"):
        return f"{kind}: skipped ({r.get('detail') or r.get('output', '')})"
    if kind == "tests":
        cov = f", coverage {r['coverage']}%" if r.get("coverage") is not None else ""
        return (f"tests: {'PASS' if r['passed'] else 'FAIL'} (`{r['command']}` exit {r['exit']}{cov})\n"
                + ("" if r["passed"] else digest(r["output"], 2500)))
    if kind == "run":
        txt = f"run: {'PASS' if r['passed'] else 'FAIL'}: {r['detail']}"
        if not r["passed"] or r.get("smoke_failed"):
            txt += f"\nsmoke output:\n{r['output'][-1500:]}\napp log (tail):\n{r['log'][-2000:]}"
        return txt
    return f"{kind}: {r}"
