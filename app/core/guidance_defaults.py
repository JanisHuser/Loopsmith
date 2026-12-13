"""Default values for the "Development guidance" settings: Structure · Test · Quality · Run.

Kept apart from config.py so the long texts and presets do not drown the plain settings. Every key here is a
global default that a project can override (see guidance.py).
"""

G_STRUCT, G_TEST, G_QUAL, G_RUN = ("Guidance · Structure", "Guidance · Test", "Guidance · Quality", "Guidance · Run")
GATE = ("off", "report", "block")

# Rule syntax, one rule per line, `#` starts a comment (see guidance.parse_rules):
#   require: a, b/            paths that must exist (trailing / = directory)
#   forbid:  glob, glob       paths that must not exist
#   tests:   glob, glob       test files may only live here (test files = test_*.py, *_test.py, *.test.*, *.spec.*)
#   naming:  files=snake_case dirs=snake_case     snake_case | kebab-case | camelCase | PascalCase | any
#   layers:  api -> services -> repository        a layer may import the ones to its right, never to its left
#   max:     depth=4 files_per_dir=20
#   ignore:  glob, glob       excluded from every structure rule
STRUCTURE_PRESETS = {
    "auto": "",
    "python-package": """require: README.md, pyproject.toml, src/, tests/
tests:   tests/**
forbid:  src/**/test_*.py, *.bak, *_old.*, *.orig
naming:  files=snake_case dirs=snake_case
max:     depth=5 files_per_dir=25""",
    "fastapi-service": """require: README.md, app/, app/main.py, tests/
tests:   tests/**
forbid:  app/**/test_*.py, *.bak, *_old.*, *.orig
naming:  files=snake_case dirs=snake_case
layers:  app/api -> app/services -> app/db
max:     depth=5 files_per_dir=25""",
    "node-ts": """require: README.md, package.json, src/
tests:   test/**, tests/**, src/**/*.test.*, src/**/*.spec.*
forbid:  *.bak, *_old.*, *.orig
naming:  files=kebab-case dirs=kebab-case
max:     depth=5 files_per_dir=25""",
    "react-vite": """require: README.md, package.json, index.html, src/
tests:   src/**/*.test.*, tests/**
forbid:  *.bak, *_old.*, *.orig
naming:  dirs=kebab-case
max:     depth=6 files_per_dir=30""",
    "custom": "",
}

DEFAULT_STRUCTURE_POLICY = """- One responsibility per module; split files that do several unrelated things.
- Configuration in one place, read from the environment; no hard-coded secrets or URLs.
- No business logic in routes, controllers or UI components: they call services.
- Unit tests mirror the source layout (src/pkg/x.py -> tests/unit/test_x.py)."""

DEFAULT_TEST_POLICY = """- Write unit tests for every new module, in the location the structure rules define.
- Acceptance tests under .loopsmith/acceptance/ are separate and locked; never copy or special-case them.
- Never weaken, skip or delete a test to make it pass; fix the code. When a ticket deliberately changes behaviour
  a unit test pins (a placeholder "not implemented" test, an old interface), update the test to the new behaviour.
- Tests are fast and deterministic: no network, no sleeps, no real time or randomness without seeding.
- Run the full test suite before you finish."""

DEFAULT_QUALITY_POLICY = """- Clear, specific names; no abbreviations a newcomer would not understand.
- No dead code, commented-out code, debug prints or leftover TODOs.
- Handle errors explicitly; never swallow exceptions silently.
- No magic numbers or duplicated logic: name constants and extract shared helpers."""

DEFAULT_RUN_POLICY = """- Running the app is separate from testing: start it in the background, wait until it is ready,
  exercise the main path once (smoke), read the logs, and always stop it again.
- Never start a server in the foreground; never leave processes running.
- A library or CLI has no start command: its smoke command runs it once directly."""

GUIDANCE_FIELDS = {
    # ---- structure
    "STRUCTURE_PRESET": (G_STRUCT, "Layout preset", "select", "auto",
                         "auto = the planner picks a layout that fits the stack; custom = only your rules below",
                         tuple(STRUCTURE_PRESETS)),
    "STRUCTURE_RULES": (G_STRUCT, "Extra structure rules", "text", "",
                        "added to the preset. One per line: "
                        "require:, forbid:, tests:, naming:, layers:, max:, ignore:"),
    "STRUCTURE_POLICY": (G_STRUCT, "Structure policy", "text", DEFAULT_STRUCTURE_POLICY,
                         "free text for planner, builder and reviewer"),
    "STRUCTURE_GATE": (G_STRUCT, "Structure gate", "select", "report",
                       "off · report = show violations · block = project is only done without violations", GATE),
    # ---- test
    "TEST_POLICY": (G_TEST, "Test policy", "text", DEFAULT_TEST_POLICY, "free text for builder and reviewer"),
    "TEST_AFTER_CHANGE": (G_TEST, "Builder runs tests after every change", "bool", True, ""),
    "TEST_REQUIRE_UNIT": (G_TEST, "Builder writes its own unit tests", "bool", True,
                          "separate from the locked acceptance tests; needed for coverage"),
    # ---- quality
    "QUALITY_GATE": (G_QUAL, "Quality gate", "select", "report",
                     "off · report = show findings · block = project is only done when all goals are met", GATE),
    "QUALITY_POLICY": (G_QUAL, "Quality policy", "text", DEFAULT_QUALITY_POLICY,
                       "free text for what tools cannot measure; the reviewer judges it"),
    "Q_MAX_LINT_ERRORS": (G_QUAL, "Max lint errors", "int", 0, ""),
    "Q_TYPECHECK": (G_QUAL, "Type check must pass", "bool", True, "mypy / tsc --noEmit"),
    "Q_MAX_COMPLEXITY": (G_QUAL, "Max cyclomatic complexity per function", "int", 10, "0 = off"),
    "Q_MAX_FUNC_LINES": (G_QUAL, "Max lines per function", "int", 60, "0 = off"),
    "Q_MAX_FILE_LINES": (G_QUAL, "Max lines per file", "int", 500, "0 = off"),
    "Q_MIN_COVERAGE": (G_QUAL, "Min test coverage (%)", "int", 70, "0 = off"),
    "Q_MAX_DUPLICATION": (G_QUAL, "Max duplicated code (%)", "int", 3, "jscpd; 100 = off"),
    "Q_SECURITY": (G_QUAL, "Security findings from severity", "select", "medium",
                   "off · low · medium · high", ("off", "low", "medium", "high")),
    "Q_SECRETS_SCAN": (G_QUAL, "Scan for committed secrets", "bool", True, "gitleaks"),
    "Q_MAX_SUPPRESSIONS": (G_QUAL, "Max suppression comments", "int", 5,
                           "# noqa, # type: ignore, eslint-disable, @ts-ignore … so lint is fixed, not silenced"),
    # ---- run
    "RUN_POLICY": (G_RUN, "Run policy", "text", DEFAULT_RUN_POLICY, "free text for builder and reviewer"),
    "RUN_IN_VERIFY": (G_RUN, "Run the app in every verification round", "bool", True,
                      "start → ready → smoke → stop; a failure fails the round"),
    "RUN_READY_TIMEOUT": (G_RUN, "Ready timeout (s)", "int", 60, ""),
    "RUN_SMOKE_TIMEOUT": (G_RUN, "Smoke test timeout (s)", "int", 60, ""),
}
