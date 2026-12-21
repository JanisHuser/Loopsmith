"""Configuration. Environment variables give the defaults; the Settings page overrides them at runtime
(stored in <data>/settings.json). Access values as attributes, e.g. `config.LLM_MODEL` — always current."""
import json
import os
import re
import threading
from pathlib import Path
from typing import Any

DATA_DIR = Path(os.environ.get("LOOPSMITH_DATA", "./data")).resolve()
PROJECTS_DIR = DATA_DIR / "projects"
PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
SETTINGS_FILE = DATA_DIR / "settings.json"

# key: (group, label, type, default, help[, options])
# types: str, int, float, secret, text (multi-line), bool, select (options = allowed values)
FIELDS: dict[str, tuple[Any, ...]] = {
    "LLM_PROVIDER": ("Model", "Provider", "select", "openai",
                     "the kind of AI system at the base URL: openai = anything OpenAI-compatible (llama-server, "
                     "Ollama, vLLM, LM Studio, OpenAI); anthropic = Claude (base URL https://api.anthropic.com/v1). "
                     "Your project's code is sent to a hosted provider", ["openai", "anthropic"]),
    "LLM_BASE_URL": ("Model", "Base URL", "str", "http://localhost:8080/v1",
                     "llama-server, Ollama (…:11434/v1), LM Studio, vLLM or a paid API"),
    "LLM_MODEL": ("Model", "Model name", "str", "local-model", "the name the server expects"),
    "LLM_API_KEY": ("Model", "API key", "secret", "local", "llama-server --api-key, or the provider's key"),
    "LLM_WORKERS": ("Model", "More model servers (workers)", "text", "",
                    "one per line: base URL, then optional model=<name> roles=builder,review,… slots=<calls at once> "
                    "key=<api key> provider=openai|anthropic think=off (no thinking first: a thinking model like "
                    "qwen3 on a slow machine), e.g. http://macbook.local:8080/v1 model=qwen2.5-coder-7b roles=ask "
                    "slots=1. "
                    "Each model call goes to the least busy server that takes its role; an unreachable one is skipped "
                    "for a minute. Roles: requirements, planning, builder, leaf, tests, review, ask"),
    "REVIEW_MODEL": ("Models per role", "Legacy: reviewer + test-writer model", "str", "",
                     "superseded by the per-role models below"),
    "MODEL_REQUIREMENTS": ("Models per role", "Thinker + Realist (concept, user stories, chat)", "str", "", "empty = default model"),
    "MODEL_PLANNING": ("Models per role", "Planning (plan, contract, feature planning)", "str", "",
                       "few calls: use your strongest model"),
    "MODEL_BUILDER": ("Models per role", "Builder (build, fix, build chats)", "str", "", "most tokens go here: fast + good at code"),
    "LLM_SWAP": ("Model", "One model at a time on the default server", "bool", False,
                 "the default model server holds one model at a time and loads the one a call names (llama-server "
                 "router mode with --models-max 1, or Ollama): Loopsmith gives the models turns, does all the work a "
                 "loaded model has before switching, and plans every feature ahead on the planning model"),
    "SWAP_MAX_HOLD": ("Model", "Longest model turn (s)", "int", 1800,
                      "with one model at a time: after this long a model takes no new runs while another waits"),
    "SWAP_LINGER": ("Model", "Model turn grace (s)", "int", 20,
                    "with one model at a time: a model that just went idle keeps its turn this long, for the next "
                    "ticket of a lane"),
    "MODEL_LEAF": ("Models per role", "Leaf worker (small specified tickets)", "str", "",
                   "a fast 7-8B coder that fits the GPU; empty = the builder model"),
    "LEAF_SKIP_FAILING": ("Models per role", "Skip a leaf model that keeps failing", "bool", True,
                          "while the leaf model finished at most 1 of 8 of its runs in the last 3 hours, tickets start "
                          "on the builder model; after that it is tried again"),
    "MODEL_TESTS": ("Models per role", "Test-writer (locked acceptance tests)", "str", "", "strong and thorough"),
    "MODEL_REVIEW": ("Models per role", "Reviewer (independent judge)", "str", "", "ideally a different model than the builder"),
    "MODEL_ASK": ("Models per role", "Ask chats", "str", "", "anything fast"),
    "CONTEXT_FROM_SERVER": ("Model", "Fit the context budget to the server", "bool", True,
                            "ask each model server how large its context window is and never plan for more than it "
                            "keeps (a server cuts off the start of a longer prompt without telling)"),
    "LLM_TEMPERATURE": ("Model", "Temperature", "float", 0.3, ""),
    "LLM_MAX_TOKENS": ("Model", "Max output tokens per call", "int", 8192, ""),
    "LLM_TIMEOUT": ("Model", "Request timeout (s)", "int", 900, "slow local models need a long timeout"),
    "LLM_STALL_TIMEOUT": ("Model", "Stall timeout (s)", "int", 180,
                          "abort and retry a call that sends nothing for this long; 0 = no streaming"),
    "LLM_OUTAGE_WAIT": ("Model", "Wait for an unreachable model server (s)", "int", 600,
                        "when no model server can be reached a call tries again every 10 s for this long before "
                        "its run fails, so a restarting model server does not end the loop; 0 = fail at once"),
    "CONTEXT_BUDGET": ("Model", "Context budget (tokens)", "int", 48000, "keep below the server's context size"),
    "MODEL_HOST_URL": ("Model host", "Model host URL", "str", "", "e.g. http://gpu-pc:8079 — enables downloads"),
    "MODEL_HOST_TOKEN": ("Model host", "Model host token", "secret", "", "the --token of model_host.py"),
    "OLLAMA_URL": ("Model host", "Ollama URL", "str", "", "e.g. http://gpu-pc:11434 — alternative to the model host"),
    "STORY_SCORING": ("Stories", "Scoring weights", "str",
                      "business_value:3, user_impact:2, clarity:1, risk:-1, complexity:-1",
                      "criteria the Realist scores 1-5 and their weights; the score orders the backlog"),
    "STORY_MIN_CLARITY": ("Stories", "Minimum clarity", "int", 3,
                          "stories with a lower clarity score are flagged for clarification"),
    "STORY_GATE": ("Stories", "Completeness gate", "select", "warn",
                   "warn = build anyway and list incomplete stories; block = only build when every story is ready",
                   ["warn", "block"]),
    "DEFINITION_OF_DONE": ("Stories", "Definition of Done", "text",
                           "All acceptance criteria verified (locked acceptance test or reviewer)\n"
                           "Unit tests added or updated, and passing\n"
                           "No new lint, type or structure findings\n"
                           "README updated when behaviour changes",
                           "applies to every story, one item per line"),
    "APPROVE_CONCEPT": ("Approvals", "Approve the product concept", "bool", False,
                        "the loop waits for you before building from the Thinker's concept"),
    "APPROVE_REQUIREMENTS": ("Approvals", "Approve the user stories", "bool", False,
                             "the loop waits for you before planning"),
    "APPROVE_ARCHITECTURE": ("Approvals", "Approve the architecture", "bool", False,
                             "the loop waits after planning: contract, stack and features"),
    "APPROVE_SCOPE": ("Approvals", "Approve scope changes", "bool", False,
                      "user stories added after planning need your approval before they are built"),
    "APPROVE_ACCEPTANCE": ("Approvals", "Accept the final implementation", "bool", False,
                           "a verified project waits for your acceptance before it is completed"),
    "WORKERS": ("Queue", "Workers", "int", 3,
                "how many queue items (chat turns and loop tasks) run at once; chats are picked first and one worker "
                "is always kept free for them"),
    "LEAF_PARALLEL": ("Queue", "Leaves at once", "int", 1,
                      "specified leaves of one feature built side by side, each in a clone of its own "
                      "(docs/parallel-leaves.md); 1 = one at a time. Workers must be at least this + 1 (one stays "
                      "free for chats)"),
    "LEAF_SHARED_FILES": ("Queue", "Files leaves never share", "text", "",
                          "one glob per line: a leaf that names one of them runs alone (a name without / matches in "
                          "any folder, dir/** everything under it); empty = dependency manifests and lock files "
                          "(requirements*.txt, pyproject.toml, setup.py/cfg, package.json, package-lock.json, "
                          "yarn.lock, pnpm-lock.yaml, Cargo.toml/lock, go.mod/sum), __init__.py, migrations/**, "
                          "alembic/**"),
    "LLM_PARALLEL": ("Queue", "Model calls at once", "int", 1,
                     "on the default model server; calls beyond this (and beyond the slots of the other model "
                     "servers) wait, chats first; raise it when the server serves several requests at once "
                     "(llama-server --parallel N); 0 = no limit"),
    "MAX_ITERATIONS": ("Loop", "Max fix iterations per run", "int", 6, ""),
    "RESUME_ON_START": ("Loop", "Continue interrupted builds when Loopsmith starts", "bool", False,
                        "a build that was running when Loopsmith stopped (a restart, a reboot, a new version) is "
                        "queued again by itself, at most 3 times an hour; off = it waits for Continue loop"),
    "MAX_AGENT_STEPS": ("Loop", "Max tool steps per agent task", "int", 60, ""),
    "AGENT_STEP_ROUNDS": ("Loop", "Step-limit rounds per worker run", "int", 3,
                          "at the step limit a worker writes a checkpoint (changes, next steps), its conversation is "
                          "compacted to it and it gets the step limit again; after this many rounds it must report"),
    "PLAN_AHEAD": ("Features", "Features planned ahead", "int", 2,
                   "with one model at a time: the Scrum Master plans the features that may start now and at most this "
                   "many after them; the next one is planned when a feature ends"),
    "BUILD_MODE": ("Features", "Build mode", "select", "features",
                   "features = the architecture (F0) for the whole system, then feature by feature, every ticket "
                   "checked by QA; all_at_once = build every task, then verify and fix everything. Applies to new "
                   "plans.",
                   ["features", "all_at_once"]),
    "TASK_MAX_RETRIES": ("Features", "Retries per ticket", "int", 1,
                         "a worker run that does not finish goes back to READY this many times, then FAILED"),
    "TICKET_QA_MAX_FAILS": ("Features", "QA failures per ticket", "int", 3,
                            "a ticket that fails QA goes back to the backlog with priority A; after this many failures "
                            "in a row it is FAILED instead (0 = no limit)"),
    "TICKET_JUDGE_ROUNDS": ("Features", "Times the QA agent sends a ticket back", "int", 2,
                            "a ticket that names no files is read by the QA agent once its checks pass. The agent "
                            "sends it back at most this many times since the ticket was last given to a worker; "
                            "after that its checks decide, as for a specified leaf, and the feature's QA round holds "
                            "the feature's requirements (0 = no limit)"),
    "TICKET_MAX_FAILURES": ("Features", "Failures per ticket (in all)", "int", 8,
                            "every failure of a ticket counts: a worker run that does not finish, a QA failure, the "
                            "feature's QA sending it back. After this many the ticket is FAILED and waits for you; "
                            "nothing resets the count except you giving it to a worker, continuing a feature that "
                            "stopped for you or reopening it (0 = no limit)"),
    "FINISH_MAX_REFUSALS": ("Features", "Refused finishes per worker run", "int", 3,
                            "a worker whose finish QA's checks refuse this many times in one run stops there: the "
                            "run counts as a failure of the ticket (so a stuck ticket reaches the supervisor) instead "
                            "of trying to finish again and again (0 = no limit)"),
    "TICKET_SUPERVISE_AFTER": ("Features", "Supervisor after same-reason failures", "int", 3,
                               "a ticket that fails this many times in a row for the same reason (the same tests, "
                               "checks, missing modules or gate) gets a supervisor's diagnosis before its next worker "
                               "run; a stuck ticket about to be FAILED gets one first. Workers get 3 runs to follow a "
                               "diagnosis, even past the other limits (0 = never)"),
    "LANE_HALT_AFTER": ("Features", "Halt a lane when tickets share a failure", "int", 2,
                        "when this many tickets of one feature that are not done fail for the same reason (the same "
                        "missing module, failing test or broken app), the feature's lane halts: its running leaves "
                        "stop, the supervisor diagnoses the shared cause once, and DevOps (environment), the plan's "
                        "repair or a repair ticket on the builder model brings the project back to a working state "
                        "before the lane goes on (0 = never)"),
    "WORKER_STATUS_MINUTES": ("Features", "Worker status update every (min)", "int", 5,
                              "a worker writes a short status update to its ticket at least this often (0 = off)"),
    "STUB_LOOP": ("Features", "Build stories from stubs", "bool", False,
                  "a story is designed as typed functions with empty bodies, and each body is written in one model "
                  "call and checked by its own tests, instead of planning the story into tickets. Only for Python "
                  "projects Loopsmith starts itself; stories are then built one at a time"),
    "FEATURE_ON_FAIL": ("Features", "When a feature fails QA", "select", "stop",
                       "stop = the loop stops after the feature's QA rounds, or when its requirements pass but a "
                       "ticket is not done, and asks you (continue = more rounds, or "
                       "skip the feature); carry_over = move on to the next feature automatically",
                       ["stop", "carry_over"]),
    "FEATURE_MAX_ITERATIONS": ("Features", "QA rounds per feature", "int", 3,
                              "after this many rounds of feature-wide QA its failing requirements are carried over"),
    "EXPLOITER": ("Exploiter", "Attack the app before delivery", "select", "features",
                  "once everything else passes, the exploiter attacks a throwaway copy of the app in a sandbox without "
                  "a network and proves each defect with a script; what it proves goes back to the workers. features = "
                  "before every feature is delivered, and the whole project at the end; final = only the whole project "
                  "(features are delivered before); off. Needs sandboxes",
                  ["features", "final", "off"]),
    "EXPLOITER_BLOCKS_FROM": ("Exploiter", "Severity that blocks", "select", "medium",
                              "exploits of at least this severity must be fixed before delivery; smaller ones are only "
                              "listed (Quality page, REPORT.md)",
                              ["low", "medium", "high", "critical"]),
    "EXPLOITER_MAX_HUNTS": ("Exploiter", "Searches for new exploits", "int", 2,
                            "how often it looks for new exploits in one feature (or the whole project) until that "
                            "holds; after that only the known ones are fired again, so fixing always comes to an end"),
    "COMMAND_TIMEOUT": ("Loop", "Shell command timeout (s)", "int", 300, ""),
    "TOOL_OUTPUT_LIMIT": ("Loop", "Tool output limit (chars)", "int", 8000, "longer outputs are truncated"),
    "SANDBOX_ENV_AGENT": ("Sandbox", "DevOps agent sets up the sandbox", "select", "auto",
                          "auto = when sandboxes are on (never installs into Loopsmith's own container); always; off",
                          ["auto", "always", "off"]),
    "PROD_CHECK_FIXES": ("Sandbox", "DevOps prod fixes before QA", "int", 2,
                         "before every QA round DevOps checks that the app starts in a fresh prod sandbox (base + "
                         "prod playbooks only); when it does not but does in the dev sandbox, the DevOps agent fixes "
                         "the playbooks, up to this many times (0 = check only)"),
    "SANDBOX": ("Sandbox", "Command isolation", "str", "container",
                "container = each project runs its commands in its own Docker container; off = inside Loopsmith"),
    "SANDBOX_IMAGE": ("Sandbox", "Sandbox image", "str", "loopsmith-sandbox:3", "built automatically from sandbox/Dockerfile"),
    "SANDBOX_MAX": ("Sandbox", "Sandboxes in use at once", "int", 4,
                    "an agent requests a sandbox with its first command and gives it back when it is done; beyond "
                    "this many (over all projects) it waits for a free one. 0 = no limit"),
    "SANDBOX_IDLE_MINUTES": ("Sandbox", "Remove idle sandboxes after (min)", "int", 10,
                             "the main workspace's sandbox is removed once nobody used it for this long, and made "
                             "again from the provisioned image when needed (prod sandboxes live for one use anyway). "
                             "0 = keep them"),
    "SANDBOX_CPUS": ("Sandbox", "CPUs per sandbox", "float", 4.0, ""),
    "SANDBOX_MEMORY": ("Sandbox", "Memory per sandbox", "str", "6g", "e.g. 4g, 8g"),
    "SANDBOX_WEB_PORT": ("Sandbox", "Port of the demo's web UI", "int", 8091,
                         "the Sandboxes page shows the web UI of the app in your demo from this port of Loopsmith, apart "
                         "from Loopsmith's own pages; with Docker the port must be published. 0 = desktop only. Takes "
                         "effect after a restart"),
    "SANDBOX_PROVIDER": ("Sandbox", "Sandbox provider", "select", "docker",
                         "where sandboxes are created (with Terraform); docker = containers on the local Docker daemon",
                         ["docker"]),
    "TERRAFORM_BIN": ("Sandbox", "Terraform binary", "str", "terraform", "path or command name of terraform"),
    "GITHUB_TOKEN": ("GitHub", "GitHub token", "secret", "", "fine-grained PAT: Contents + Pull requests RW (+ Administration to create repos)"),
    "GITHUB_OWNER": ("GitHub", "Owner / org for new repos", "str", "", "empty = the token's user"),
    "PRICE_INPUT_PER_M": ("Cost", "Input price per 1M tokens", "float", 0.0, "0 for local models"),
    "PRICE_OUTPUT_PER_M": ("Cost", "Output price per 1M tokens", "float", 0.0, ""),
    "GPU_WATTS": ("Cost", "Power draw while generating (W)", "float", 0.0, "whole PC, e.g. 300"),
    "KWH_PRICE": ("Cost", "Electricity price per kWh", "float", 0.0, ""),
    "COST_CURRENCY": ("Cost", "Currency", "str", "CHF", ""),
}
# "Development guidance": Structure · Test · Quality · Run. Global defaults; projects may override them.
from .guidance_defaults import GUIDANCE_FIELDS  # noqa: E402

FIELDS.update(GUIDANCE_FIELDS)
GUIDANCE_KEYS = list(GUIDANCE_FIELDS)

# The Settings page's table of contents: section -> (description, its groups in display order).
SECTIONS: dict[str, tuple[str, list[str]]] = {
    "Models": ("Which models the agents use and where they run.", ["Model", "Models per role", "Model host"]),
    "Workflow": ("How the loop plans, builds and verifies, and where it waits for you.",
                 ["Loop", "Queue", "Features", "Exploiter", "Stories", "Approvals"]),
    "Development guidance": ("Defaults for every project: how code is structured, tested, checked and run. "
                             "Each project can override them in its Guidance tab.",
                             ["Guidance · Structure", "Guidance · Test", "Guidance · Quality", "Guidance · Run"]),
    "Environment": ("Where project commands run and where code is pushed.", ["Sandbox", "GitHub"]),
    "Cost": ("What a run costs: tokens and electricity.", ["Cost"]),
}


def section_of(group: str) -> str:
    return next((s for s, (_, groups) in SECTIONS.items() if group in groups), "Other")


def _display_order(key: str) -> tuple[int, int]:
    group = FIELDS[key][0]
    names = [g for _, groups in SECTIONS.values() for g in groups]
    return (names.index(group) if group in names else len(names), list(FIELDS).index(key))

_lock = threading.Lock()
_cache = {"mtime": None, "data": {}}


def _cast(kind, v):
    if kind == "bool":
        return v if isinstance(v, bool) else str(v).strip().lower() in ("1", "true", "yes", "on")
    if kind == "int":
        return int(float(v))
    if kind == "float":
        return float(v)
    return "" if v is None else str(v)


def _overrides() -> dict:
    with _lock:
        try:
            m = SETTINGS_FILE.stat().st_mtime
        except FileNotFoundError:
            return {}
        if m != _cache["mtime"]:
            _cache["data"] = json.loads(SETTINGS_FILE.read_text() or "{}")
            _cache["mtime"] = m
        return _cache["data"]


# Settings renamed when sprints became features: a value saved or set under the old name still applies.
RENAMED = {"FEATURE_ON_FAIL": "SPRINT_ON_FAIL", "FEATURE_MAX_ITERATIONS": "SPRINT_MAX_ITERATIONS"}
OLD_VALUES = {"BUILD_MODE": {"sprints": "features"}}


def _raw(key: str):
    """The value saved on the Settings page, else the environment's, under the key or its old name; None if unset."""
    o = _overrides()
    for k in (key, RENAMED.get(key)):
        if k and k in o:
            return o[k]
    for k in (key, RENAMED.get(key)):
        if k and k in os.environ:
            return os.environ[k]
    return None


def value(key: str):
    kind, default = FIELDS[key][2], FIELDS[key][3]
    v = _raw(key)
    if v is None:
        return default
    v = _cast(kind, v)
    return OLD_VALUES.get(key, {}).get(v, v)


HIDDEN = "********"
_WORKER_KEY = re.compile(r"(?<![\w-])key=(\S+)")


def hide_keys(text: str) -> str:
    """LLM_WORKERS as the UI gets it: each server's `key=` hidden. The setting is text, so its keys were returned
    to everyone who can reach GET /api/settings."""
    return _WORKER_KEY.sub(f"key={HIDDEN}", text or "")


def restore_keys(text: str, stored: str) -> str:
    """LLM_WORKERS as it is saved: a line that comes back with its key hidden keeps the key stored for its URL.
    ValueError when there is none (a new server, or its URL was changed): the key has to be typed."""
    keys = {}
    for line in (stored or "").splitlines():
        if (m := _WORKER_KEY.search(line)) and line.split():
            keys[line.split()[0].rstrip("/")] = m.group(1)
    out = []
    for line in (text or "").splitlines():
        m = _WORKER_KEY.search(line)
        if m and m.group(1) == HIDDEN:
            url = line.split()[0].rstrip("/")
            if url not in keys:
                raise ValueError(f"LLM_WORKERS: no key is stored for {url}: type its key instead of {HIDDEN}")
            line = line[:m.start(1)] + keys[url] + line[m.end(1):]
        out.append(line)
    return "\n".join(out)


def public() -> list[dict]:
    """For the UI: secrets are reported as set / not set, never returned; the keys in LLM_WORKERS are hidden."""
    out = []
    for k in sorted(FIELDS, key=_display_order):
        spec = FIELDS[k]
        group, label, kind, default, help_ = spec[:5]
        v = hide_keys(value(k)) if k == "LLM_WORKERS" else value(k)
        old = RENAMED.get(k, "")
        source = "settings" if k in _overrides() or old in _overrides() else (
            "env" if k in os.environ or old in os.environ else "default")
        secret = kind == "secret"
        row = {"key": k, "section": section_of(group), "group": group, "label": label, "type": kind, "help": help_,
               "source": source,
               "value": "" if secret else v, "is_set": bool(v), "default": None if secret else default}
        if len(spec) > 5:
            row["options"] = list(spec[5])
        out.append(row)
    return out


def update(changes: dict) -> None:
    """None or a missing key leaves a value alone; '' on a non-secret resets it to the env/default."""
    workers_now = str(value("LLM_WORKERS")) if changes.get("LLM_WORKERS") else ""  # value() takes the lock itself
    with _lock:
        data = json.loads(SETTINGS_FILE.read_text() or "{}") if SETTINGS_FILE.exists() else {}
        for k, v in changes.items():
            if k not in FIELDS or v is None:
                continue
            kind = FIELDS[k][2]
            data.pop(RENAMED.get(k, ""), None)  # the new name replaces a value saved under the old one
            if v == "" and kind not in ("secret", "text"):
                data.pop(k, None)
                continue
            if k == "LLM_WORKERS":
                v = restore_keys(str(v), workers_now)
            check_value(k, v)
            data[k] = _cast(kind, v) if kind != "secret" else str(v)
        SETTINGS_FILE.write_text(json.dumps(data, indent=2))
        os.chmod(SETTINGS_FILE, 0o600)
        _cache["mtime"] = None


def check_value(key: str, v) -> None:
    """Raise ValueError for a value a field cannot take (bad number, option not in the list)."""
    spec = FIELDS[key]
    kind = spec[2]
    try:
        cv = _cast(kind, v)
    except (TypeError, ValueError):
        raise ValueError(f"{key}: not a valid {kind}: {v!r}") from None
    if kind == "select" and cv not in spec[5]:
        raise ValueError(f"{key}: must be one of {', '.join(spec[5])}")
    if kind in ("int", "float") and cv < 0:
        raise ValueError(f"{key}: must not be negative")
    if key == "LLM_WORKERS":
        from . import workers  # workers imports config
        workers.parse(cv)


def reset(key: str) -> None:
    """Drop the saved override so the env/default applies again (works for every type)."""
    with _lock:
        data = json.loads(SETTINGS_FILE.read_text() or "{}") if SETTINGS_FILE.exists() else {}
        data.pop(key, None)
        data.pop(RENAMED.get(key, ""), None)
        SETTINGS_FILE.write_text(json.dumps(data, indent=2))
        _cache["mtime"] = None


ROLE_KEYS = {"requirements": "MODEL_REQUIREMENTS", "chat-requirements": "MODEL_REQUIREMENTS",
             "chat-realist": "MODEL_REQUIREMENTS",
             "thinker": "MODEL_REQUIREMENTS", "realist": "MODEL_REQUIREMENTS",
             "chat-requirement-files": "MODEL_REQUIREMENTS",
             "planning": "MODEL_PLANNING", "scrum": "MODEL_PLANNING", "devops": "MODEL_BUILDER",
             "chat-systems": "MODEL_PLANNING", "designer": "MODEL_PLANNING", "leaf": "MODEL_BUILDER",
             "merger": "MODEL_BUILDER", "builder": "MODEL_BUILDER", "fixer": "MODEL_BUILDER",
             "chat-build": "MODEL_BUILDER", "leaf": "MODEL_LEAF",
             "verifier": "MODEL_TESTS", "reviewer": "MODEL_REVIEW", "qa": "MODEL_REVIEW", "supervisor": "MODEL_REVIEW",
             "exploiter": "MODEL_REVIEW",
             "chat-ask": "MODEL_ASK"}
ROLES = [("MODEL_REQUIREMENTS", "Requirements"), ("MODEL_PLANNING", "Planning"), ("MODEL_BUILDER", "Builder"),
         ("MODEL_LEAF", "Leaf worker"), ("MODEL_TESTS", "Test-writer"), ("MODEL_REVIEW", "Reviewer"),
         ("MODEL_ASK", "Ask chats")]


def model_for(role: str | None) -> str:
    """Model for an agent role like 'builder:T3' or 'chat-requirements'; falls back to the default model. A leaf
    worker without a model of its own gets the builder's."""
    phase = (role or "").split(":")[0]
    key = ROLE_KEYS.get(phase)
    if key and value(key):
        return value(key)
    if key == "MODEL_LEAF" and value("MODEL_BUILDER"):
        return value("MODEL_BUILDER")
    if phase in ("verifier", "reviewer", "qa", "supervisor", "exploiter") and value("REVIEW_MODEL"):  # legacy setting
        return value("REVIEW_MODEL")
    return value("LLM_MODEL")


def role_models() -> list[dict]:
    return [{"key": k, "label": l, "model": value(k), "effective": model_for(next(r for r, kk in ROLE_KEYS.items() if kk == k))}
            for k, l in ROLES]


def setup_done() -> bool:
    return bool(_overrides().get("_setup_done"))


def mark_setup_done(done: bool = True) -> None:
    with _lock:
        data = json.loads(SETTINGS_FILE.read_text() or "{}") if SETTINGS_FILE.exists() else {}
        data["_setup_done"] = done
        SETTINGS_FILE.write_text(json.dumps(data, indent=2))
        _cache["mtime"] = None


def __getattr__(name):
    if name in FIELDS:
        v = value(name)
        if name == "REVIEW_MODEL":
            return v or value("LLM_MODEL")
        if name == "LLM_BASE_URL":
            return v.rstrip("/")
        return v
    raise AttributeError(name)
