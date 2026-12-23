# Loopsmith: working on the code

`docs/requirements/` says what Loopsmith does, one file per requirement. `docs/design.md` says how it works and why. This
file holds the code layout and the rules for changing it. Three things come first:

1. A change of behaviour starts with its requirement file: change or add it (a draft; only the user agrees), then the code.
2. No feature without a requirement, no rule in two places, no code nothing calls.
3. Test and Run are separate: passing tests never prove that the app runs, a running app never counts as a test.

## Structure

```
app/
  main.py        the engine: loop, chats, sandboxes; the only writer of data/. Alone it is all of Loopsmith
  web/           the web process in front of it: pages and reads (main.READS), the rest is forwarded (engine)
  api/           HTTP routes, one router per area; access (the key, on every request); webui (a sandboxed app's web UI,
                 on a port of its own)
  chat/          chats: sessions, questions as cards, files, the build's progress as a chat
  loop/          orchestration: pipeline (the build), features (the stories, one after another), stubstory + stubfill (design,
                 tests, filling, the ladder), acceptance, build, verify (gates), ticket_qa, finish_gate, supervision,
                 attack + audit, plan_repair, environment, delivery, actions (what the user decides), workqueue + runner
                 (every background job), resume
  agents/        one base agent (base), a role is a subclass; runtime (the tool-calling loop), tools (ToolBox), access (what a
                 run may write), briefs (prompt text several roles share)
  project/       the project's data and its rules, no LLM: requirement_files, system_files, filed (the files as what the
                 loop builds), feature_plan, stub_plan, tickets, clarify, decisions, exploits, numbers, skills, …
  workspace/     the repository and the sandboxes, no LLM: branches, clones, stubs, contracts, stubgate, contractwatch, layers,
                 structure, quality, phases (test, run), sandbox, provision, leases, arena, github, …
  domain/        what the work is made of, imports core only: criteria, checks, tickets (the state machine), budgets
  core/          config, store, llm, providers, workers, swap, usage, drain
  skills/        what agents know: <group>/<name>/SKILL.md
  static/        the UI: vanilla JS, no build step, one file per page or area
sandbox/         the image of the sandboxes
model-host/      a program for the GPU machine, standard library only
benchmarks/      a project of its own: measures a model as a stub filler or a coding worker
tests/unit/      mirrors app/
```

Every module says in its docstring what it is for. Layers, top to bottom: `docs/architecture/loopsmith.md`.

- New concern, new module in the package of its layer. Agents never import the loop or the chats at module level.
- **A role** is a subclass of `ToolAgent`, `OneShot`, `Judge` or `ChatAgent` with what differs as class attributes, `task()` and
  its tools. It returns its result; the loop decides when it runs and what is saved. Prompt text lives in skills.
- **A skill gives knowledge, the run gives permission.** A new kind of write permission is a rule in `agents/access.py`, never
  a branch in `ToolBox`. Whoever wrote something never judges it.
- **Requirement files are the source.** Never write a requirement into `project.json`: change the file, `filed.sync` follows.
  Agents save drafts, the user agrees (an API route), code writes `done`.
- **The contract is code.** Signatures and contract lines are the Designer's, tests the Verifier's, bodies whoever fills
  them. Everybody else disputes.
- **No dead ends.** Every refusal names what the run can do next. Whatever a gate can fail on, someone must be able to
  correct without the user.
- **A rule about data is checked where the data is written**, not only in a prompt, and again where it is used.
- **States change along their table** (`domain/tickets.py`, `project/stub_plan.py`); budgets only count up.
- `store.mutate` changes `project.json`, never load → change → save. Inside a story's job `store.workspace(pid)` is its clone;
  `store.main_workspace(pid)` is the main copy.
- Background work goes through the work queue (`runner.launch`, `chat/sessions.py`). Never start a thread for model work.
- A new GET route that only reads files belongs into `web/main.READS`. The web process never writes and never starts work.
- Settings are declared once, in `config.FIELDS`; the Settings page renders them. What a request must not be able to change
  (the access key, `SANDBOX`) is an environment variable and no setting.
- A new AI system is a module in `core/providers/`. Nothing else calls a model server.
- An exploit is run in the arena only, and the arena never gets a network back.
- What an agent writes goes through `ToolBox`. `.git/` is locked for everyone, `.loopsmith/` for builders.

## Test

```bash
.venv/bin/python -m pytest -q
```

- Every module of `app/` has tests in `tests/unit/<package>/test_<module>.py`: fast, offline, no model, no Docker.
- `tests/unit/loop/test_whole_build.py` runs whole builds: real git, clones, gates and commands, the answers of the models
  written down. It finds what breaks between the parts. It says nothing about whether a model can do the work.
- Never weaken a test to make it pass. A test of behaviour that is gone is deleted with it.
- `tests/unit/api/test_contract.py` pins what every GET route answers on a fixed project (keys and types), the UI's contract.
  After a deliberate change: `CONTRACT_RECORD=1 .venv/bin/python -m pytest -q tests/unit/api/test_contract.py`.
- A prompt or a skill is tried with a real model before it counts. `tests/real/whole_build.py` runs a whole build with one
  and writes a report; the suite does not run it.

## Quality

```bash
.venv/bin/ruff check app tests && .venv/bin/mypy && for f in app/static/*.js; do node --check "$f"; done
```

Nothing is reported, and it stays that way. No suppression comment without a reason beside it.

## Run

```bash
LOOPSMITH_DATA=/tmp/loopsmith-dev LLM_BASE_URL=http://127.0.0.1:11434/v1 LLM_MODEL=<model> .venv/bin/uvicorn app.main:app --port 8090
cat /tmp/loopsmith-dev/access.key
```

As two processes, so that the pages can restart while a build goes on:

```bash
LOOPSMITH_DATA=/tmp/loopsmith-dev LLM_BASE_URL=… LLM_MODEL=… .venv/bin/uvicorn app.main:app --port 8091 &
LOOPSMITH_DATA=/tmp/loopsmith-dev LOOPSMITH_ENGINE=http://127.0.0.1:8091 .venv/bin/uvicorn app.web.main:app --port 8090
```

- After a UI change, open the page: Lanes (a lane, a ticket, the full view), Requirements, Chat (a question card, a mockup),
  Code, Sandboxes, Exploitation, Guidance, Quality, Usage, Models, Settings; light, dark and phone; no error in the console.
- Before a restart of an instance that builds: `POST /engine/drain`, wait until `GET /engine/drain` says it is safe.
- Stop what you started.

Setup once: `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest pytest-cov ruff mypy`.
