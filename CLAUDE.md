# Loopsmith — development guidance

Loopsmith builds software in a requirements → plan → build → verify loop and enforces four kinds of guidance on
its agents: **Structure, Test, Quality, Run** (see `docs/development-guidance.md`). Work on Loopsmith itself
follows the same four areas. Test and Run are separate steps: passing tests never proves the app runs, and
running the app never counts as a test.

## Structure

```
app/                 FastAPI backend, one module per concern
  config.py            settings (env → Settings page → data/settings.json); FIELDS drives the Settings UI
  guidance_defaults.py default texts + structure presets for the guidance settings
  guidance.py          effective guidance (global + project overrides), agent prompt block
  structure.py         structure rules: parse, validate a planned layout, check a workspace (no LLM)
  phases.py            Test phase (run_tests + coverage) and Run phase (start → ready → smoke → stop)
  mockups.py           UI mockups (docs/mockups/*.html + .json markups) and the designer agent's tools
  tickets.py           ticket pool (pure functions); reports and QA findings live in the comment thread
  task_tools.py        read_task / read_comments / write_comment: how agents work with a ticket
  quality.py           static analysis, quality goals, locked analyzer configs, baseline
  pipeline.py          the loop: plan, acceptance checks, build/fix, verify (gates), report
  tools.py / agent.py  agent tools and the tool-calling loop
  livecalls.py         in-memory record of model calls (input + streamed output) for the Debug page
  resources.py         hardware numbers for the Debug page (this server, model host GPU, Ollama, sandboxes)
  static/              vanilla JS UI, no build step (app.js core, one file per page/area)
sandbox/             per-project sandbox image (analyzers are installed here)
model-host/          stdlib-only helper that runs on the GPU PC
tests/unit/          pytest suite, mirrors app/ (test_<module>.py)
tests/fakes/         fake servers for manual runs (mock LLM, fake HF/llama/ollama); not tests
docs/                design specs
```

- New backend concern → new module in `app/`, not more code in `pipeline.py` or `main.py`.
- Settings are declared once in `config.FIELDS` (guidance ones in `guidance_defaults.GUIDANCE_FIELDS`); the
  Settings page renders them automatically. Types: str, int, float, secret, text, bool, select.
- Everything an agent writes into a project goes through `ToolBox`; `.loopsmith/` stays locked for the builder.
- Keep the mock LLM (`tests/fakes/mock_llm.py`) in step with prompt changes: it matches on phrases in the
  system prompts ("implementation plan", "senior software engineer", "FAILS verification", "UI designer", …).

## Test

```bash
.venv/bin/python -m pytest -q
```

- Every new or changed module in `app/` gets tests in `tests/unit/test_<module>.py`.
- Tests are fast and offline: no LLM, no Docker, no network. Use `tmp_path` workspaces; the `conftest.py`
  fixture isolates settings.
- Never weaken a test to make it pass.

## Quality

```bash
.venv/bin/ruff check app tests
.venv/bin/mypy
node --check app/static/*.js
```

- Config is in `pyproject.toml` (line length 120, complexity 15).
- Older modules still carry lint/type debt (about 74 ruff and 16 mypy findings at the time of writing). The rule
  is **no new findings**: new modules must be clean, and fix findings in the lines you touch. Don't do drive-by
  mass reformatting.
- No suppression comments (`# noqa`, `# type: ignore`) unless there is no reasonable alternative; then say why.

## Run

Without a GPU, with the scripted mock model (sandbox off, data in a throwaway folder):

```bash
.venv/bin/uvicorn tests.fakes.mock_llm:app --port 8081 &
LOOPSMITH_DATA=/tmp/loopsmith-dev SANDBOX=off LLM_BASE_URL=http://127.0.0.1:8081/v1 LLM_MODEL=mock .venv/bin/uvicorn app.main:app --port 8090
```

- Open http://localhost:8090, create a local project, draft requirements, run the loop. The mock builds a
  calculator with a deliberate bug and a deliberately broken check, so the fix and dispute paths both run.
- After UI changes, check the page in the browser (Settings → Development guidance; project tabs Work, Requirements,
  Conversations, Mockups (draw a box, send markups), Guidance, Quality incl. the requirement matrix, Code, Demo, Usage; Workspace → Debug) and the browser console for errors.
- Project notes are markdown files in the project's `docs/notes/` (`app/notes.py`); there is no separate knowledge store.
- Stop the servers afterwards.

Setup once: `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest pytest-cov ruff mypy`.
