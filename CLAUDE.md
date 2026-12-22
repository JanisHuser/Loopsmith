# Loopsmith — development guidance

Loopsmith builds software in a requirements → plan → build → verify loop and enforces four kinds of guidance on
its agents: **Structure, Test, Quality, Run** (see `docs/development-guidance.md`). Work on Loopsmith itself
follows the same four areas. Test and Run are separate steps: passing tests never proves the app runs, and
running the app never counts as a test.

## Structure

```
app/                   FastAPI backend, one package per layer, one module per concern
  main.py                the engine: assembles the app (routers, startup, middleware, static UI); alone it is all of
                         Loopsmith in one process
  web/                   the web process in front of the engine: main (the engine's routes; READS run here on the
                         files inside store.reads_only, the rest is forwarded), engine (forward, WebSocket relay, the
                         mirrored work queue)
  api/                   HTTP routes, one router per area (projects, requirement_files (list, agree), sandbox, git,
                         settings, models, …); deps.py;
                         webui (an app of its own on SANDBOX_WEB_PORT: relays the web UI of the app in a sandbox)
  core/                  config (env → Settings page → data/settings.json; FIELDS drives the Settings UI),
                         guidance_defaults + guidance (effective guidance, agent prompt block), store (projects,
                         events, sessions; in_feature / in_leaf: which clone workspace() is), jsonl (reads the append-only logs, skipping damaged lines), gitenv (git in the engine runs no hook and
                         no fsmonitor of a workspace), llm, workers (the model servers a call
                         can go to: LLM_BASE_URL + LLM_WORKERS, each with its provider; slots per model where the
                         server says (router --parallel); placed(): an agent run stays on one server, the default first,
                         only_default() keeps it off the slow ones), providers (one adapter per AI system:
                         openai-compatible, anthropic; context windows, slots), swap (one model at a time on the GPU:
                         models take turns, a run holds its model's turn, LLM_SWAP; a run placed elsewhere takes none),
                         livecalls + resources + usage
                         (Debug page), models, drain (before a restart: no agent run starts, the ones in flight
                         end; GET/POST /engine/drain)
  domain/                what the work is made of, no LLM, imports only core: criteria (stable ids REQ-1.3: a changed
                         text is a new criterion), tickets (the state machine: which status may follow which; set_status
                         checks it for leaves), budgets (a ticket's ledger, counted only up; a new budget is a recorded
                         grant), runs (one record per agent run in runs.jsonl: role, ticket, calls, tokens, outcome,
                         refused finishes), metrics (rolled up per role group and ticket; GET .../metrics),
                         checks (a check's result per criterion from its TAP/pytest output; held to the criteria in
                         scope: a later feature may claim criteria, `"criteria": ["REQ-1.9"]`, feature_plan.later_criteria),
                         leaves (a specified leaf: at most 3 criteria and 3 files, its interface, done_when tests named
                         before the code; each criterion of a feature in exactly one leaf; its footprint, shared files
                         (LEAF_SHARED_FILES) and which leaves may run beside each other), ladder (a leaf's escalation:
                         leaf model, again, builder model, supervisor's diagnosis, the user)
  project/               the project's data and its rules, no LLM: requirements (edits keep checks valid),
                         concept, stories, requirement_files (the format of docs/requirements/<story>/<name>.md
                         and story.md, refused at the save with what to fix; agree: only the user's), system_files
                         (the same for docs/architecture/<system>.md), filed (the files as what the loop builds: an
                         agreed story is a feature, its requirement files are requirements that keep their REQ
                         handle; sync at every look, done written by code), tickets (pool; reports/QA findings live
                         in comments), ticket_deps
                         (dependency rules: what a ticket waits for, its ancestors' dependencies and its sub-tasks
                         included; a circle of waiting is refused where it would be set and opened in data that has
                         one), checkrules (what an acceptance check must be to count: it runs its tests (no echo,
                         no grep over them) and their file is there, every test can fail (no swallowed or
                         always-true assertion, no test under two criteria's names), the project's test framework, a test per
                         criterion, no start of the app, no skips), clarify,
                         headlines (the lines on a project's card), lifecycle, notes (docs/notes/*.md), mockups
                         (docs/mockups/*.html + .json markups), board,
                         exploits (what the exploiter proved, with its script),
                         attack_plan (what is attacked, the attack methods and how far each one is),
                         feature_plan (the feature plan's rules), stub_plan (the stubs, their states along one table,
                         the ladder's step of each, entry points and requirements, measures),
                         plan_commands (the plan's commands and what a
                         correction may change), skills (loads SKILL.md files)
  skills/<group>/<name>/SKILL.md what agents know, grouped by role (builder, attacker, devops, planner,
                         product, reviewer, chat): a description (when to use it), the tools it needs, the jobs that may
                         load it, the instructions. A project's own are in its .loopsmith/skills/
  workspace/             the project's repo and sandboxes, no LLM: shell (run_shell), sandbox (one per workspace:
                         main, each feature's clone and the user's demo; prod ones live for one use, fresh_prod),
                         idle (removes the main sandbox when unused), plancheck (tries the plan's commands out), leases (agents request a
                         sandbox with their first command, SANDBOX_MAX at once), demo (the user's own checkout; a new sandbox on every Start app, removed on Stop), clones (a clone per feature; main is the hub; the locked
                         checks' authoritative copy: a lane publishes the files its Verifier changed, right after
                         they are written), leafclones (a clone per leaf built beside others, off the feature's
                         clone, its hub; merge tests it on the feature branch and undoes it when red), provision (Terraform behind pluggable providers, Docker first),
                         arena (a throwaway copy of the app in a sandbox without a network, the only place it is
                         attacked), tunnel (a local port that leads to a port inside a sandbox), playbooks (ansible/base|dev|prod.yml, profiles, the provisioned image's tag), branches
                         (one per feature), commits (messages), gitview, github, structure (rules; twins: a new module with the name of an existing one, and stray: new
                         code in a top-level directory the project has none in, each refused once at write_file and
                         when a leaf is specified, and said in the task of a leaf specified before), phases (Test:
                         run_tests + coverage; Run: start → ready → smoke → stop), quality (analysis, goals,
                         locked configs, baseline), screenshots, longrun,
                         treeguard (what an agent's shell command changed, and undoing it), syntax (whether files an agent
                         wrote still parse: a merge's, and said in the answer of every write and edit), routes (a web
                         route that is never reached, declared below one that matches its URL: said at the write that
                         adds it and first in a refused finish),
                         ticketwork (what a ticket changed over all its runs, and undoing it), appstate (the
                         database files git ignores in a clone: cleared before a leaf's next run and before a merge
                         is tested, so a check runs on what a fresh checkout has),
                         stubs (the functions a designer left empty, what each calls, a body from an answer and
                         into its file, a module's imports), stubgate (the gate of one stub: its tests and the
                         typecheck of its body; the imports a typecheck asks for, which code adds; a body held to
                         its contract lines, a test held to the refusals they state),
                         contracts (the contract lines above a function, read in any language: @serves, @calls,
                         @refuses), contractwatch (a stub's tests run under a watcher; its report against the lines),
                         watchers/<language>/ (what runs inside the sandbox beside the tests and reports what each
                         function called and what left it; python: a pytest plugin)
  agents/                one base agent (base.py: Agent, with ToolAgent for runs with tools and OneShot for one JSON
                         answer); a role is a subclass that declares its skills, tools, permissions and task; judge.py
                         is the base of the read-only judges, chat.py's ChatAgent of the chats; no run control
                         runtime (tool-calling loop), tools (ToolBox), task_tools, briefs (shared prompt text), context (the bundle a
                         worker on a spec'd leaf starts with),
                         access (what each kind of run may write, and the format a saved file must keep: one
                         table each, ToolBox asks them),
                         thinker, realist, architect, verifier, builder, reviewer, devops, scrum_master,
                         the stub-based loop's roles (loop/stubstory.py calls the designer, the leaf builder, the
                         stub worker and the ContractVerifier; a chat addresses the authors; the BodyReviewer is
                         not called yet): authors (the chats that write requirement and system files, @requirements
                         and @architect), designer (the contract as stubs; its finish is refused while a function
                         it added has a body, a requirement has no entry point, an entry point is no function, or a function the
                         skeleton left for its story is reached from no entry point), stubs
                         (LeafBuilder: one body in one call; StubWorker: tools on one stub's file),
                         ContractVerifier, BodyReviewer,
                         exploiter (attacks the app in the arena and proves what it finds; ExploitJudge decides
                         whether that is a defect),
                         supervisor (why a ticket keeps failing),
                         ui_designer (mockups), chat (the agents a chat addresses with @name, sticky until another is named; ask_user
                         puts questions to the user as a card)
  loop/                  orchestration only: workqueue (one queue for chat turns and loop tasks, workers, chats
                         first; a feature's job runs in its own lane), runner (jobs as queue tasks, stop, status,
                         per-lane step), pipeline (the loop), planning,
                         acceptance, build, verify (gates), fixing, report, features (schedules them side by
                         side), ticket_qa, finish_gate (QA's checks when a worker calls finish; a leaf's done_when
                         tests and its own criteria of each requirement's check: the others are never its to make
                         pass, ticket_qa files them as a bug of the feature), parent_review (a leaf is held to its checks; its parent is reviewed once all its
                         sub-tasks are done, a finding reopens the leaf that owns the file or becomes a new leaf), supervision (a
                         diagnosis for a ticket stuck on the same failure), leafmodel (a leaf model that keeps failing
                         is skipped for a while), resume (a build the engine's restart interrupted: marked, or
                         queued again by itself with RESUME_ON_START), attack (the exploiter before a delivery:
                         replay, hunt, confirm, judge), audit (a project that is only attacked: p["exploiter"] =
                         "only"), plan_repair (corrects a plan whose
                         commands do not work, keeping only what provably gets further), discovery, environment,
                         changes (queued edits), actions (user decisions), stubfill (a design becomes the stub
                         plan; a stub climbs the ladder until its gate passes; at the dispute step code asks the
                         Verifier and, when the test stays or the last body fails the revised one too, the
                         designer), stubstory (how a Python project Loopsmith
                         starts is built: a story from stubs, inside its feature's job; no Scrum Master, code
                         makes the tickets no stub stands for: the skeleton, a requirement for a reviewer),
                         delivery (what reaches the remote: a
                         feature once it ends; branch flow in workspace/branches.py)
  chat/                  chats: sessions (turns as queue items, a saved per-chat queue for messages sent while busy,
                         blocking question cards), questions (card parsing), files (uploads in
                         .loopsmith/sessions/files/, linked to messages or with #name),
                         implementation (the Implementation progress chat), realist_review (the batch
                         Realist's questions as a card from @realist in the chat)
  static/                vanilla JS UI, no build step (inspect.js runs inside a sandboxed app; app.js core, one file per page/area; agents.js: each agent's
                         colour, shape and icon; lanes.js: the Lanes page's lane map and its error state (a ticket that
                         waits for the user); lanepanel.js: its side bar (a lane or a ticket) and a lane in full;
                         phone.js: the phone layout (head, tab bar, Projects, lane cards, requirements sheet);
                         requirements.js: the read-only Requirements page, stories and requirements are edited on Stories;
                         reqfiles.js: the requirement files and system files on that page, with Agree)
sandbox/               per-project sandbox image (analyzers are installed here)
model-host/            stdlib-only helper that runs on the GPU PC
tests/unit/            pytest suite, mirrors app/ (tests/unit/<package>/test_<module>.py)
tests/fakes/           fake servers for manual runs (mock LLM, fake HF/llama/ollama); not tests
docs/                  design specs
```

- New backend concern → new module in the package of its layer, not more code in `loop/pipeline.py` or an
  `api/` router. core, project and workspace never import agents, loop, chat or api; agents never
  import loop or chat at module level. Where an agent tool must start loop work (the Thinker's handover,
  start_implementation), import the loop module inside the tool.
- A new role is a skill in `app/skills/<group>/` (the group of the role that uses it) and a subclass of `ToolAgent`, `OneShot`, `Judge` or `ChatAgent` in `agents/`
  (class attributes for what differs, `task()`, its tools as methods named in `hooks()`); it returns its result. The
  loop decides when it runs, what is saved, and raises `runner.Stopped`. Prompt text lives in skills, not in Python.
- A skill gives knowledge and tools; the run gives permission (`access`, `guard` and `grants()` of its class).
  A new kind of write permission is a rule in `agents/access.py`, never a branch in `ToolBox`.
  Checking stays a run of its own: the agent that wrote the code never judges it, whatever skill it loads.
- Requirement files are the source of what is built (`project/filed.py`): never write a requirement of a story of
  files into project.json by hand, change the file and let `filed.sync` follow. Only the user agrees (the API route);
  an agent saves drafts only (`agents/access.FORMATS`), code writes `done`.
- Once a project has stubs (`stubfill.designed`), every worker on a ticket keeps the design: its stubs come with the
  task (skill `designed-code`), a signature or a stub's test is disputed, never changed, the ticket is not split, and
  the finish gate checks the design (`stubfill.kept`). The ticket QA judge is asked only when a ticket changed more
  than Python code.
- No dead ends: every refusal a worker gets names what it can do next in the same run (a tool or a skill). Whatever a
  gate can fail on, someone must be able to correct without the user: the code, the tests, the environment, a check,
  or the plan itself (plan_repair).
- A rule about the project's data is checked where the data is written, not only in a prompt: in the function every
  tool and API route goes through (tickets.add / set_depends / set_parent, Verifier.register_check and its finish,
  the Reviewer's submit_verdict: a FAIL names the criterion that is not met), again where it is used (verify.run_check never runs a check that cannot pass; tickets.refresh blocks a circle), and
  data that already breaks it is repaired when the project loads (tickets.migrate) or before the next round
  (acceptance.ensure_checks).
- An exploit counts only when Loopsmith's own run of its script works, in the arena and nowhere else: never run one
  without a sandbox, never give the arena a network after setup. "Not attacked" is reported, never shown as a pass.
- The engine is the only writer of data/. A read the web process serves runs inside `store.reads_only` (a write
  raises): a new GET route that only reads files goes into `web/main.READS`, one that needs the engine's memory or
  sandboxes, or changes anything, is forwarded (the default). The web process never starts work.
- Background work goes through the work queue (`loop/workqueue.py`): loop jobs via `runner.launch`, chat turns via
  `chat/sessions.py`. Never start a thread for LLM work yourself. Chats are picked before tasks; a chat that writes
  to the project waits while the project's task runs, read-only chats run beside it. Feature jobs run in lanes
  (`runner.launch(..., lane=sid)`), side by side.
- Inside a feature's job, `store.workspace(pid)` is the feature's clone (`store.in_feature`); chats, delivery and the
  Code tab use `store.main_workspace(pid)`. Features run in parallel: change project.json with `store.mutate`, never
  load → change → save.
- Settings are declared once in `config.FIELDS` (guidance ones in `guidance_defaults.GUIDANCE_FIELDS`); the
  Settings page renders them automatically. Types: str, int, float, secret, text, bool, select.
- Everything an agent writes into a project goes through `ToolBox`; `.loopsmith/` stays locked for the builder, and
  `.git/` for every role (git would run what is written there, in the engine).
- A new AI system is a module in `core/providers/` (complete, models, window; calls stay in the OpenAI chat shape)
  listed in `providers.ALL`; never call a model server with httpx outside `core/providers/`.
- Keep the mock LLM (`tests/fakes/mock_llm.py`) in step with prompt changes: it matches on phrases in the
  system prompts ("implementation plan", "senior software engineer", "FAILS verification", "UI designer", …); the
  requirements chat's mock asks its questions with ask_user, so the question card shows up in a manual run.

## Test

```bash
.venv/bin/python -m pytest -q
```

- Every new or changed module in `app/` gets tests in `tests/unit/<package>/test_<module>.py`.
- Tests are fast and offline: no LLM, no Docker, no network. Use `tmp_path` workspaces; the `conftest.py`
  fixture isolates settings.
- Never weaken a test to make it pass.
- `tests/unit/api/test_contract.py` pins what every GET route answers (keys and types) on a fixed project: the UI's
  contract while the backend is redesigned (docs/build-loop-redesign.md). A route may add keys, never drop or retype
  one. Record again only after a deliberate change: `CONTRACT_RECORD=1 .venv/bin/python -m pytest -q
  tests/unit/api/test_contract.py`.

## Quality

```bash
.venv/bin/ruff check app tests
.venv/bin/mypy
node --check app/static/*.js
```

- Config is in `pyproject.toml` (line length 120, complexity 15).
- Older modules still carry lint/type debt (about 47 ruff and 8 mypy findings at the time of writing). The rule
  is **no new findings**: new modules must be clean, and fix findings in the lines you touch. Don't do drive-by
  mass reformatting.
- No suppression comments (`# noqa`, `# type: ignore`) unless there is no reasonable alternative; then say why.

## Run

Without a GPU, with the scripted mock model (sandbox off, data in a throwaway folder):

```bash
.venv/bin/uvicorn tests.fakes.mock_llm:app --port 8081 &
LOOPSMITH_DATA=/tmp/loopsmith-dev SANDBOX=off LLM_BASE_URL=http://127.0.0.1:8081/v1 LLM_MODEL=mock .venv/bin/uvicorn app.main:app --port 8090
```

Or as two processes, the engine and the web process in front of it (restart the web process any time; a build goes
on):

```bash
LOOPSMITH_DATA=/tmp/loopsmith-dev SANDBOX=off LLM_BASE_URL=http://127.0.0.1:8081/v1 LLM_MODEL=mock .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8091 &
LOOPSMITH_DATA=/tmp/loopsmith-dev SANDBOX=off LOOPSMITH_ENGINE=http://127.0.0.1:8091 .venv/bin/uvicorn app.web.main:app --port 8090
```

- Open http://localhost:8090, create a local project, draft requirements, run the loop. The mock plans
  a setup command that fails (plan repair corrects it) and builds a calculator with a deliberate bug and a deliberately
  broken check: the finish gate refuses the worker's finish, it
  fixes the bug and disputes the check, so the fix and dispute paths both run.
  The calculator is a Python project Loopsmith starts, so it is built from stubs: the architecture is one ticket
  made by code, the designer makes `add` and `sub` stubs, the first body of `sub` is deliberately wrong, so the
  second step of the ladder runs.
- After UI changes, check the page in the browser (Settings → Development guidance; New project (`#/new`); project tabs
  Lanes (open a lane, a ticket, the full view), Requirements (open one), Chat (answer a question card; open a screen under Mockups in the chat sidebar,
  draw a box in the full-screen studio, send markups), Code, Sandboxes, Exploitation (its lanes and the setup form), the menu of the project's name → Full log, Stories, Guidance, Quality incl. the
  requirement matrix, Usage; Workspace → Models, Debug; light and dark) and the browser console for errors.
- Project notes are markdown files in the project's `docs/notes/` (`app/project/notes.py`); there is no separate knowledge store.
- Stop the servers afterwards.

Setup once: `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest pytest-cov ruff mypy`.
