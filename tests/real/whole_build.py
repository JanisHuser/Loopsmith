"""A whole build with a real model: Loopsmith is started with a data folder of its own, two small stories are agreed,
and the build runs to its end. Not part of the test suite: it needs a model server and takes minutes to hours.

    .venv/bin/python tests/real/whole_build.py                                      # Ollama, qwen3:8b
    .venv/bin/python tests/real/whole_build.py --url http://127.0.0.1:8080/v1 --model local-model --stories 1

What it leaves in data/real/<time>/: `report.md` (what came of each story, the steps the stubs took, the time per kind
of run), `events.log` (everything Loopsmith said) and `loopsmith.log`. The page shows the build while it runs.

What the model writes is run on this computer, unless a Docker sandbox is asked for (--sandbox container). On a Mac it
runs under sandbox-exec: it writes only in that folder and in the temporary ones, and cannot read ~/.ssh or the
keychains.
"""
import argparse
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STORIES = {
    "add-in-the-shell": ("Add in the shell", "Someone in a terminal adds two whole numbers.", "Print a sum",
                         "`python calc.py add A B` prints the sum of two whole numbers.",
                         ["`python calc.py add 7 2` → prints `9`, exit code 0",
                          "`python calc.py add -3 1` → prints `-2`, exit code 0"]),
    "subtract-in-the-shell": ("Subtract in the shell", "Someone in a terminal subtracts two whole numbers.",
                              "Print a difference",
                              "`python calc.py sub A B` prints the first whole number minus the second.",
                              ["`python calc.py sub 7 2` → prints `5`, exit code 0",
                               "`python calc.py sub 2 7` → prints `-5`, exit code 0"])}
GOAL = "A command line calculator in one Python file, calc.py. Standard library only. Tests with pytest."
CONTEXT = 16384  # what Ollama is asked to keep; its own default cuts prompts off without telling


class Api:
    def __init__(self, port: int, data: Path):
        self.base, self.key = f"http://127.0.0.1:{port}", data / "access.key"

    def __call__(self, method: str, path: str, body: dict | None = None):
        head = {"Content-Type": "application/json", "Authorization": f"Bearer {self.key.read_text().strip()}"}
        sent = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(self.base + path, sent, head, method=method)
        with urllib.request.urlopen(request, timeout=60) as r:
            return json.loads(r.read() or b"null")


def with_context(url: str, model: str) -> str:
    """Ollama keeps a small window unless the model says otherwise: a variant of the model that says so (its weights
    are shared, it takes no space). Any other server: the model as it is."""
    base = url.removesuffix("/v1")
    body = {"model": f"{model}-ctx{CONTEXT // 1024}k", "from": model, "parameters": {"num_ctx": CONTEXT},
            "stream": False}
    request = urllib.request.Request(f"{base}/api/create", json.dumps(body).encode(),
                                     {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=120):
            return str(body["model"])
    except urllib.error.HTTPError as e:
        if e.code == 404 and "11434" not in url:
            return model
        raise SystemExit(f"Ollama does not have {model}: {e.read().decode(errors='replace')[:200]}") from e
    except OSError as e:
        raise SystemExit(f"No model server answers at {url}: {e}") from e


def fenced(command: list[str], out: Path) -> list[str]:
    """The command under macOS's sandbox: it writes in `out` and the temporary folders only."""
    if platform.system() != "Darwin" or not shutil.which("sandbox-exec"):
        return command
    home = Path.home()
    may = "".join(f'(subpath "{p}")' for p in (out, "/private/tmp", "/private/var/folders", "/dev"))
    hidden = "".join(f'(subpath "{home / p}")' for p in (".ssh", "Library/Keychains", ".aws", ".config/gh"))
    rules = f"(version 1)(allow default)(deny file-write*)(allow file-write* {may})(deny file-read* {hidden})"
    return ["sandbox-exec", "-p", rules, *command]


def start(args: argparse.Namespace, out: Path, model: str) -> subprocess.Popen:
    env = {**os.environ, "LOOPSMITH_DATA": str(out), "SANDBOX": args.sandbox, "LLM_BASE_URL": args.url,
           "LLM_MODEL": model, "LLM_THINK": "true" if args.think else "false", "LLM_STALL_TIMEOUT": "1800",
           "LLM_TIMEOUT": "3600", "PYTHONDONTWRITEBYTECODE": "1",
           "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}"}
    command = [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(args.port), "--log-level", "warning"]
    command = fenced(command, out) if args.sandbox == "off" else command
    log = (out / "loopsmith.log").open("w")
    return subprocess.Popen(command, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)


def agree(api: Api, data: Path, n: int) -> str:
    """The project with its stories, agreed."""
    pid = api("POST", "/api/projects", {"name": "calc"})["id"]
    api("PUT", f"/api/projects/{pid}/meta", {"description": GOAL})  # not at the start: that opens a chat about it
    for folder, (title, why, name, says, examples) in list(STORIES.items())[:n]:
        story = data / "projects" / pid / "workspace/docs/requirements" / folder
        story.mkdir(parents=True)
        (story / "story.md").write_text(f"---\ntitle: {title}\n---\n{why}\n")
        lines = "\n".join(f"- {e}" for e in examples)
        (story / f"{name.lower().replace(' ', '-')}.md").write_text(
            f"---\ntitle: {name}\nstatus: draft\n---\n{says}\n\n## Examples\n{lines}\n")
        api("POST", f"/api/projects/{pid}/requirement-files/agree", {"name": folder})
    return str(pid)


def follow(api: Api, pid: str, out: Path, hours: float) -> dict:
    """Write down what Loopsmith says until the build has ended. The project then."""
    until, at = time.time() + hours * 3600, 0
    with (out / "events.log").open("w") as log:
        while time.time() < until:
            p = api("GET", f"/api/projects/{pid}")
            said = api("GET", f"/api/projects/{pid}/events?offset={at}")
            at = said["offset"]
            for e in said["events"]:
                print(time.strftime("%H:%M:%S"), e["text"], file=log, flush=True)
                print(time.strftime("%H:%M:%S"), (e["text"].splitlines() or [""])[0][:150], flush=True)
            if p["status"] in ("done", "error", "stopped", "needs_attention") and not p.get("running"):
                return p
            time.sleep(5)
    return api("GET", f"/api/projects/{pid}")


def report(api: Api, p: dict, model: str, minutes: float) -> str:
    n = api("GET", f"/api/projects/{p['id']}/metrics")
    rows = [f"# A whole build with {model}", "", f"{time.strftime('%Y-%m-%d %H:%M')}, {platform.platform()}, "
            f"{minutes:.0f} minutes. Ended as **{p['status']}**: {p.get('phase_detail', '')}", "",
            "| Story | Status | Stubs filled | At the first call | Per minute | Disputes |",
            "|---|---|---|---|---|---|"]
    status = {f["id"]: f["status"] for f in (p.get("plan") or {}).get("features") or []}
    rows += [f"| {s['id']} {s['goal']} | {status.get(s['id'], '')} | {s['filled']}/{s['stubs']} | {s['first_call']} % "
             f"| {s['per_minute']} | {s['disputes']} |" for s in n["stories"]]
    rows += ["", "| Kind of run | Calls | Tokens | Minutes |", "|---|---|---|---|"]
    rows += [f"| {k} | {v['calls']} | {v['tokens']} | {v['minutes']} |" for k, v in n["project"]["kinds"].items()]
    rows += ["", "| Stub | State | Step |", "|---|---|---|"]
    rows += [f"| `{s['name']}` | {s['state']} | {s['step']} |" for s in n["stubs"]]
    return "\n".join(rows) + "\n"


def main() -> int:
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--url", default="http://127.0.0.1:11434/v1")
    a.add_argument("--model", default="qwen3:8b")
    a.add_argument("--think", action="store_true", help="let the model think before each answer")
    a.add_argument("--stories", type=int, default=2, choices=(1, 2))
    a.add_argument("--sandbox", default="off", choices=("off", "container"))
    a.add_argument("--port", type=int, default=8899)
    a.add_argument("--hours", type=float, default=6)
    args = a.parse_args()
    model = with_context(args.url, args.model)
    out = ROOT / "data/real" / time.strftime("%m%d-%H%M")
    out.mkdir(parents=True)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))  # Loopsmith is stopped as well
    server, api, began = start(args, out, model), Api(args.port, out), time.time()
    try:
        for _ in range(60):
            try:
                api("GET", "/api/projects")
                break
            except OSError:
                if server.poll() is not None:
                    raise SystemExit(f"Loopsmith did not start: see {out / 'loopsmith.log'}") from None
                time.sleep(1)
        pid = agree(api, out, args.stories)
        api("POST", f"/api/projects/{pid}/build")
        print(f"{api.base}/#{pid}  (access key: {out / 'access.key'})\nWritten to {out}", flush=True)
        p = follow(api, pid, out, args.hours)
        text = report(api, p, model, (time.time() - began) / 60)
        (out / "report.md").write_text(text)
        print("\n" + text)
        return 0 if p["status"] == "done" else 1
    finally:
        server.terminate()
        server.wait(20)


if __name__ == "__main__":
    raise SystemExit(main())
