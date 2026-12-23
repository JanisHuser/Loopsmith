"""Development guidance: the rules every agent follows, in four separate areas.

  Structure  where things live, naming, import layers      -> planner validation + structure check
  Test       which tests exist, when to run them            -> test phase
  Quality    goals, thresholds, analyzers                   -> static-analysis phase
  Run        start, ready, smoke, stop                      -> run phase

Global defaults come from Settings (config.GUIDANCE_KEYS). A project can override any key; overrides live in
project["guidance"] and are mirrored to .loopsmith/guidance.json so they travel with the repo.
"""
from . import config
from ..workspace import structure
from .guidance_defaults import STRUCTURE_PRESETS


def effective(p: dict | None) -> dict:
    """Global settings with the project's overrides on top."""
    g = {k: config.value(k) for k in config.GUIDANCE_KEYS}
    for k, v in ((p or {}).get("guidance") or {}).items():
        if k in g:
            g[k] = config._cast(config.FIELDS[k][2], v)
    return g


def sources(p: dict | None) -> dict:
    """Where each effective value comes from: project, settings, env or default."""
    over = (p or {}).get("guidance") or {}
    rows = {r["key"]: r["source"] for r in config.public() if r["key"] in config.GUIDANCE_KEYS}
    return {k: ("project" if k in over else rows.get(k, "default")) for k in config.GUIDANCE_KEYS}


def set_overrides(p: dict, changes: dict) -> dict:
    """None removes an override (inherit again); anything else is validated and stored."""
    over = dict(p.get("guidance") or {})
    for k, v in changes.items():
        if k not in config.GUIDANCE_KEYS:
            raise ValueError(f"unknown guidance key {k}")
        if v is None:
            over.pop(k, None)
            continue
        config.check_value(k, v)
        over[k] = config._cast(config.FIELDS[k][2], v)
    p["guidance"] = over
    return p


def preset_name(p: dict | None, g: dict | None = None) -> str:
    g = g or effective(p)
    name = g["STRUCTURE_PRESET"]
    if name == "auto":
        name = (((p or {}).get("plan") or {}).get("structure") or {}).get("preset") or "auto"
    return name if name in STRUCTURE_PRESETS else "auto"


def rules_text(p: dict | None, g: dict | None = None) -> str:
    g = g or effective(p)
    parts = [STRUCTURE_PRESETS.get(preset_name(p, g), ""), g["STRUCTURE_RULES"]]
    return "\n".join(x for x in parts if x and x.strip())


def rules(p: dict | None, g: dict | None = None) -> structure.Rules:
    return structure.parse_rules(rules_text(p, g))


def gate_active(g: dict, key: str) -> bool:
    return g[key] != "off"


def blocking(g: dict, key: str) -> bool:
    return g[key] == "block"


def quality_goals(g: dict) -> list[str]:
    out = [f"lint errors <= {g['Q_MAX_LINT_ERRORS']}"]
    if g["Q_TYPECHECK"]:
        out.append("type check passes")
    if g["Q_MAX_COMPLEXITY"]:
        out.append(f"cyclomatic complexity <= {g['Q_MAX_COMPLEXITY']} per function")
    if g["Q_MAX_FUNC_LINES"]:
        out.append(f"<= {g['Q_MAX_FUNC_LINES']} lines per function")
    if g["Q_MAX_FILE_LINES"]:
        out.append(f"<= {g['Q_MAX_FILE_LINES']} lines per file")
    if g["Q_MIN_COVERAGE"]:
        out.append(f"test coverage >= {g['Q_MIN_COVERAGE']}%")
    if g["Q_MAX_DUPLICATION"] < 100:
        out.append(f"duplicated code <= {g['Q_MAX_DUPLICATION']}%")
    if g["Q_SECURITY"] != "off":
        out.append(f"no security findings of severity {g['Q_SECURITY']} or higher")
    if g["Q_SECRETS_SCAN"]:
        out.append("no committed secrets")
    out.append(f"<= {g['Q_MAX_SUPPRESSIONS']} suppression comments (# noqa, eslint-disable, …): fix, don't silence")
    return out


def prompt(p: dict | None, role: str) -> str:
    """The guidance block injected into agent prompts. role: planner | designer | builder | reviewer | verifier.
    A designer gets where files belong and nothing else: it writes no test, no body and starts nothing. The presets
    to pick from are shown while none is picked. (An 8B designer read five presets and "you write your own unit
    tests" before its task.)"""
    g = effective(p)
    out = ["", "", "DEVELOPMENT GUIDANCE (configured by the user; always follow it):"]
    rt = rules_text(p, g)
    if role != "verifier":
        preset = preset_name(p, g)
        out += ["", f"## Structure (preset: {preset}; gate: {g['STRUCTURE_GATE']})"]
        if role == "planner" and preset == "auto":
            choices = ", ".join(k for k in STRUCTURE_PRESETS if k not in ("auto", "custom"))
            out.append(f"Pick the preset that fits the stack ({choices}) or 'custom', and design the layout to "
                       f"follow it.")
            out += [f"Preset {k}:\n{v}" for k, v in STRUCTURE_PRESETS.items() if v]
        if rt:
            out += ["Rules:", rt]
        if g["STRUCTURE_POLICY"].strip():
            out.append(g["STRUCTURE_POLICY"].strip())
    if role == "designer":
        return "\n".join(out)
    out += ["", "## Test", g["TEST_POLICY"].strip()]
    if role in ("builder", "planner"):
        if g["TEST_REQUIRE_UNIT"]:
            out.append("You write your own unit tests (separate from the locked acceptance tests) for the code "
                       "you add.")
        if role == "builder" and g["TEST_AFTER_CHANGE"]:
            out.append("Call run_tests after every meaningful change and read the failures.")
    if role != "verifier" and gate_active(g, "QUALITY_GATE"):
        out += ["", f"## Quality goals (gate: {g['QUALITY_GATE']})"] + [f"- {x}" for x in quality_goals(g)]
        if g["QUALITY_POLICY"].strip():
            out.append(g["QUALITY_POLICY"].strip())
        if role == "builder":
            out.append("Check them with run_quality (skill `quality`). Analyzer configs under .loopsmith/quality/ are "
                       "locked.")
    if role != "verifier":
        out += ["", "## Run (separate from testing)", g["RUN_POLICY"].strip()]
        if role == "builder":
            out.append("Use run_app to start, smoke-test and stop the app; never start servers with run_command.")
    return "\n".join(out)
