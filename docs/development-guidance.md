# Development Guidance — Design Spec

Status: implemented · 2026-12-02 (differences from the first draft are noted inline)

## 1. Goal

Give every agent in Loopsmith (and Claude Code when working on Loopsmith itself) one explicit, configurable
set of development rules. The rules cover four separate areas. Each area has its own settings, its own phase
in the verify loop, and its own results in the UI and `REPORT.md`.

| Area | Question it answers | Enforced by | Output |
|---|---|---|---|
| **Structure** | Where do things live, how are they named, who may import whom? | Planner validation + structure check | Violations (`file rule message`) |
| **Test** | Does the behaviour match the requirements? | Test phase | Pass/fail per check, coverage |
| **Quality** | Is the code clean, safe, maintainable? | Static-analysis phase | Findings vs. thresholds |
| **Run** | Does the real app start and work? | Run phase | Ready/smoke result + logs |

**Run and Test are strictly separated.** Testing never starts the app as a side effect of "checking it
works", and running the app never counts as a test.

## 2. Current state (what changes)

- `BUILDER_SYSTEM` step 4 mixes running and testing in one sentence.
- Verify loop: `setup_command` → acceptance checks → reviewer. The app is never started.
- Guidance is only free-text per-project `notes`.
- The builder is not asked to write its own unit tests, so coverage would have nothing to measure.
- Settings fields only support `str`, `int`, `float`, `secret`.

## 3. Settings

New settings group **"Development guidance"** with four sub-sections. Values in global Settings are the
defaults; each project can override any of them in its project settings (stored in the project and committed
to `.loopsmith/guidance.json`).

New field types: `text` (textarea), `bool` (checkbox), `select` (dropdown with options).

### 3.1 Structure

| Key | Type | Default |
|---|---|---|
| `STRUCTURE_PRESET` | select | `auto` (planner picks from stack): `python-package`, `fastapi-service`, `node-ts`, `react-vite`, `custom` |
| `STRUCTURE_RULES` | text | preset's rules (see below) |
| `STRUCTURE_POLICY` | text | "One responsibility per module. Config only in one place. No business logic in routes/controllers." |
| `STRUCTURE_GATE` | select | `report` (`off` / `report` / `block`) |

Rules format (one rule per line, `#` comments):

```
require:  README.md, tests/, pyproject.toml
tests:    tests/unit/**/test_*.py  mirrors  src/<pkg>/**
forbid:   src/**/test_*.py, *.bak, *_old.*, utils2.*
naming:   files=snake_case  classes=PascalCase
layers:   api -> services -> repository        # imports only flow downward
max:      depth=4  files_per_dir=20
```

Presets (examples):

- **python-package**: `src/<pkg>/`, `tests/unit/`, `tests/integration/`, `pyproject.toml`
- **fastapi-service**: `app/api/`, `app/services/`, `app/models/`, `app/db/`, `tests/` mirrors `app/`
- **node-ts**: `src/`, `test/` or `src/**/*.test.ts`, `package.json`, `tsconfig.json`
- **react-vite**: `src/components/`, `src/pages/`, `src/lib/`, colocated `*.test.tsx`

### 3.2 Test

| Key | Type | Default |
|---|---|---|
| `TEST_POLICY` | text | "Write unit tests for every new module in the location the structure rules define. Never weaken or delete a test to make it pass. Run the full suite before finish." |
| `TEST_AFTER_CHANGE` | bool | `true` — builder must call `run_tests` after every meaningful change |
| `TEST_REQUIRE_UNIT` | bool | `true` — builder writes its own unit tests (separate from locked acceptance tests) |

### 3.3 Quality

| Key | Type | Default |
|---|---|---|
| `QUALITY_GATE` | select | `report` (`off` / `report` / `block`) |
| `QUALITY_POLICY` | text | "Clear names, no dead code, explicit error handling, no magic numbers." |
| `Q_MAX_LINT_ERRORS` | int | 0 |
| `Q_TYPECHECK` | bool | true |
| `Q_MAX_COMPLEXITY` | int | 10 (cyclomatic, per function; 0 = off) |
| `Q_MAX_FUNC_LINES` | int | 60 |
| `Q_MAX_FILE_LINES` | int | 500 |
| `Q_MIN_COVERAGE` | int | 70 (%) |
| `Q_MAX_DUPLICATION` | int | 3 (%) |
| `Q_SECURITY` | select | `medium` (`off` / `low` / `medium` / `high`) |
| `Q_SECRETS_SCAN` | bool | true |
| `Q_MAX_SUPPRESSIONS` | int | 5 (`# noqa`, `eslint-disable`, `# type: ignore`, …) |

### 3.4 Run

| Key | Type | Default |
|---|---|---|
| `RUN_POLICY` | text | "Start the app in the background, wait for readiness, smoke-test the main path, always stop it." |
| `RUN_IN_VERIFY` | bool | true |
| `RUN_READY_TIMEOUT` | int | 60 (s) |
| `RUN_SMOKE_TIMEOUT` | int | 60 (s) |

## 4. Plan changes

`setup_command` stays; the plan gains three blocks. The planner must fill them from the guidance.

```json
{
  "stack": "...",
  "setup_command": "pip install -e .[dev]",
  "structure": {"preset": "python-package", "layout": ["src/calc/", "tests/unit/", "..."]},
  "test":   {"command": "pytest -q tests", "coverage_command": "pytest -q --cov=src --cov-report=json"},
  "run":    {"start": "uvicorn app.main:app --port 8000",
             "ready": "curl -sf localhost:8000/health",
             "smoke": "curl -sf localhost:8000/items",
             "stop":  "auto"},
  "contract": "...",
  "tasks": [...]
}
```

**Plan validation:** the contract's file layout and `structure.layout` are checked against the structure
rules before the plan is accepted. Violations are fed back to the planner (max 2 retries), then shown as a
warning.

## 5. Agent tools

| Tool | Who | Behaviour |
|---|---|---|
| `run_tests` | builder, reviewer | Runs `plan.test.command` (optionally a subset). Returns pass/fail + failures. |
| `run_quality` | builder, reviewer | Runs the analyzers + structure check. Returns normalized findings `file:line [category/rule] message` and threshold status. |
| `run_app` | builder, reviewer | Starts `run.start` in the background, polls `run.ready` up to the timeout, runs `run.smoke`, returns logs, **always stops** the process. |
| `run_command` | all | Unchanged, for everything else. |

`write_file` / `edit_file` return a warning (not an error) when the path breaks a structure rule.

## 6. Verify loop

```
setup → TEST (acceptance + unit, coverage) → STATIC (structure + analyzers) → RUN (start/ready/smoke/stop) → REVIEW
```

- **Test**: as today, plus the project's own unit suite and coverage.
- **Static**: deterministic, no LLM. Produces a project-level **QUALITY** row in the matrix.
- **Run**: a failed start/ready/smoke fails the round; logs go to the builder.
- **Review**: the reviewer receives all three results plus the free-text policies (structure, quality) for
  what tools cannot measure.

**Fix ordering:** quality/structure findings are only sent to the builder for code whose functional checks
already pass. Small models get confused when both arrive at once.

**Gate:** with `block`, the project is only *done* when QUALITY and STRUCTURE pass. With `report`, they are
shown but never block.

## 7. Static analysis

Analyzers by stack (JSON output, normalized into one finding format):

| Concern | Python | JS / TS | Any |
|---|---|---|---|
| Lint + complexity | ruff (incl. `C901`, `PL`) | eslint on JS (`complexity`, `max-lines-per-function`); TS via tsc | |
| Format | ruff format `--check` | prettier `--check` | |
| Types | mypy | `tsc --noEmit` | |
| Security | ruff `S` rules (bandit), severity mapped low/medium/high | eslint `no-eval`, `no-implied-eval`, `no-new-func` | |
| Layers / imports | | | built-in (`layers:` rule, Python + JS/TS imports) |
| Coverage | pytest-cov | c8 | |
| Duplication | | | jscpd |
| Secrets | | | gitleaks |
| Function / file length, suppressions | built-in (ast) | eslint | built-in |
| Structure | | | built-in structure check |

**Locked configs.** Loopsmith generates the analyzer configs (`ruff.toml`, eslint config, import-linter
contracts, …) from the settings into `.loopsmith/quality/`. They are protected like acceptance tests: the
builder can read them but cannot edit them, so it cannot loosen the rules.

**Suppression budget.** Suppression comments are counted and limited by `Q_MAX_SUPPRESSIONS`.

**Baseline for cloned repos.** On first analysis of an existing repo, current findings are stored in
`.loopsmith/quality/baseline.json`. Only *new* findings count against the gate. The baseline can be reset
from the UI.

**Sandbox image** (`loopsmith-sandbox:3`) gains: ruff, mypy, pytest-cov (pip); eslint, prettier, typescript, c8,
jscpd (npm, global); gitleaks (binary). A tool that is missing is reported as *skipped*, never as a failure.
Layer rules need no extra tool: `structure.py` resolves Python and JS/TS imports itself.

## 8. UI and report

- Settings → *Development guidance* with four collapsible sub-sections.
- Project settings → per-project overrides, showing which values are inherited.
- Matrix gets columns **Test · Run** per requirement, plus project-level rows **STRUCTURE** and **QUALITY**.
- New *Quality* tab: findings grouped by category/file, threshold status, baseline management.
- `REPORT.md` gets sections *Structure*, *Tests*, *Quality*, *Run*.

## 9. Claude Code on Loopsmith itself

`CLAUDE.md` in the repo with the same four sections:

- **Structure**: `app/` backend, `app/static/` UI, `model-host/`, `sandbox/`; fakes move to `tests/fakes/`,
  real tests go to `tests/unit/` (README commands updated).
- **Test**: `pytest -q tests/unit` (new suite; start with `config` and the verify loop).
- **Quality**: `ruff check app tests`, `ruff format --check`, `mypy app`, `node --check app/static/*.js`.
- **Run**: mock LLM + uvicorn (README recipe), then verify in the browser pane.

## 10. Known limitations

- ESLint checks JavaScript only; TypeScript gets type errors from `tsc --noEmit` but no complexity/length lint
  (that would need the typescript-eslint parser in the sandbox).
- Coverage is measured for pytest and node test commands (`npm test`, `node --test`, jest, vitest); other test
  runners show coverage as *skipped*.
- `run_quality` (builder tool) does not measure coverage; the verification round does.

## 11. Where it lives

| Concern | Module |
|---|---|
| Settings fields, defaults, presets | `app/core/config.py`, `app/core/guidance_defaults.py` |
| Effective guidance, agent prompt block | `app/core/guidance.py` |
| Structure rules | `app/workspace/structure.py` |
| Test + Run phases | `app/workspace/phases.py` |
| Static analysis, goals, baseline | `app/workspace/quality.py` |
| Plan schema, tools, verify loop, gates, report | `app/agents/architect.py` (plan schema), `app/agents/tools.py`, `app/loop/verify.py`, `app/loop/report.py` |
| API | `app/api/settings.py` (`/api/projects/{id}/guidance`, `/quality`, `/quality/run`, `/quality/baseline`) |
| UI | `app/static/guidance.js` (Guidance + Quality tabs), `models.js` (Settings), `app.js` (matrix gates) |

## 12. Implementation order (done)

1. `git init` + initial commit.
2. Settings: new field types + guidance group + per-project overrides.
3. Plan schema + planner prompt + plan validation.
4. Tools: `run_tests`, `run_app`, `run_quality`; structure check module.
5. Verify loop phases + fix ordering + gate.
6. Sandbox image analyzers; locked configs; baseline.
7. UI: matrix columns, Quality tab, report sections.
8. `CLAUDE.md` + Loopsmith's own test suite and lint setup.

## 13. Defaults

1. Global defaults, overridable per project.
2. `CLAUDE.md` in Loopsmith only (not global).
3. Gates start at `report`.
4. `git init` before any code changes.
