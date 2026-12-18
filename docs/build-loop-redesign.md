# Loopsmith redesign: web and engine, criteria, leaves, model tiers

Status: steps 1 (contract tests, tests/unit/api/test_contract.py), 2 (web and engine apart, app/web/), 3 (the
domain, app/domain/) and 4 (checks per criterion, domain/checks.py) are built, on today's code: the web process still
imports the api routers and through them the rest. Criteria are held per feature: the planner moves the criteria a
later feature delivers to it (`"criteria"` on the feature), and the verify round, ticket QA, the finish gate and the
worker's brief leave them out until then. Not built from §6 yet: verdicts cached by the code of a criterion's files.
Steps 5 and 6 are built: the Scrum Master plans specified leaves (domain/leaves.py; create_ticket refuses one over
the limits, the coverage check asks once more for a criterion no leaf delivers), a leaf's worker starts with its
context bundle (agents/context.py) and at most 40 steps, the finish gate runs its done_when tests, QA holds a leaf to
its checks and reviews its parent once all its sub-tasks are done (loop/parent_review.py). A leaf runs on MODEL_LEAF
(falls back to MODEL_BUILDER) and climbs domain/ladder.py when it fails; a run that makes no progress ends
(agents/runtime.py, outcome "no_progress"). Old-style tickets (no files) keep the old path. One GPU, several models (LLM_SWAP, core/swap.py): the server
holds one model at a time (llama-server router mode, --models-max 1); models take turns, a run or a ticket's work
holds its model's turn, the turn passes only when the loaded model has no work left; the features that may start
and the next two (PLAN_AHEAD) are planned and their checks written on the planning model before their leaves
are built, the next one whenever a feature ends (features.plan_ahead), a lane takes the
tickets of the loaded model first and holds a parent's review until the review model's turn. Leaves of one feature side by side, on
the GPU's slots and the Mac: docs/parallel-leaves.md (designed, not built). Not built yet: steps 7
(resume after restarts) and 8 (remove the old loop), batching of leaves on one model call.

Everything behind the UI may be redesigned. The UI stays as it is, and with it the HTTP API it calls. This concept
replaces the incremental plan in the former `leaf-tickets-and-model-tiers.md`, and takes over the unbuilt parts of
`harness-architecture.md` (§5: the ticket state machine, budgets that never reset, metrics).

Goal: a project like RecipeManager in a fraction of the time on the same hardware (one 12 GB GPU). The strong
model plans and judges, a small fast model builds small pieces that are fully specified, and code (not a model)
decides everything that can be decided by running a command.

## 1. What the RecipeManager run showed (Dec 2026)

- 59 h of model time for 62 tickets, 44 h of it building: 16,200 builder calls of ~9 s on one slot of
  qwen3-coder-30b, partly on the CPU: ~500 tok/s prompt, ~25 tok/s generation. 435 M prompt tokens for 3.3 M
  generated. **The cost is prompt reading**, and it grows with every step of a long run.
- A build starts at ~5.6 k tokens and grows to 20–30 k: the whole file tree, contract and every requirement, plus
  every file read so far (`read_file` output: 116 M of the builder's 333 M prompt tokens).
- **The unit of QA is too big.** 191 ticket failures: 93 the reviewer failing a whole requirement, 28 ticket-review
  prose, 37 unit tests, 17 the app's run, 13 locked checks. REQ-1 has 15 criteria built in F1 and F6; every feature
  in between re-judged all 15, so it failed in F2, F3, F4 and F5.
- **Runs circle.** 45 runs over 100 calls were 57 % of build time; 61 % of finishes were refused; TKT-60 edited for
  970 calls between two checks that contradict each other.
- **Work is redone.** 117 times a ticket went back: 77 by its own QA, 40 by a later feature round reopening done
  work. F3 and F4 were planned twice (twin tickets).
- **Nights are lost.** The PC is switched off at night; a restart threw the running build away (39 "run stopped;
  taken again"), up to an hour of work each.

## 2. Principles

1. **Criteria are the unit.** Plans, tickets, checks and verdicts are about acceptance criteria (`REQ-1.3`), never
   about a whole requirement.
2. **Code decides what a command can decide.** A model judges only what no check covers, once per piece, cached
   by the code it judged.
3. **Specify, then build.** The strong model writes a leaf so precisely that a small model only fills it in: the
   files, the signatures, the criteria, the test that shows it is done.
4. **Short runs, small context.** A run gets a context bundle assembled by code for its leaf, and ends at its leaf.
   No run lives long enough to need compaction.
5. **Every failure has a next step that is not "try again".** Escalation is a fixed ladder; a run that makes no
   progress ends; a contradiction goes to whoever can settle it.
6. **Restart-safe.** All state is on disk after every step; starting the engine continues where it stopped; a lost
   run costs one leaf.
7. **Measured.** Every run records tier, tokens, time and outcome, so a change to the harness shows in numbers.

## 3. The boundary that stays

- `app/static/` unchanged, and the routes it calls (96 distinct `/api/...` paths, plus `/desktop/{pid}` and the
  web UI relay on SANDBOX_WEB_PORT) with the JSON shapes it reads (project: `status`, `requirements`, `tickets`,
  `plan`, `running`, `lanes`, `phase_detail`, `iteration`, `stories`, `history`, ...; events; usage; queue; debug).
- The API becomes its own process, the **web** server (section 4): each route maps the engine's state to the shapes
  the UI reads (`web/views.py`) or passes a command to the engine. The engine's own model is free.
- **Contract tests** before anything moves: for each route, a recorded response from today's server (mock run) is
  the expected shape (keys and types, not values). The adapter must keep them; a UI change is the only reason to
  change them.

Kept as they are, because they work and are not where the time went: `workspace/` (sandboxes, clones, branches,
provisioning, arena, shell, treeguard), `core/providers/` and `core/workers.py`, `core/store` file layout for
events and sessions, the skills format (`SKILL.md`), the chats (`chat/`), exploitation (`loop/attack`, `audit`).

## 4. Two processes: web and engine

```
browser ──HTTP──► web  (UI files, the /api routes, views)          stateless, restart any time
                   │  reads: data/projects/** (read-only)
                   │  commands, live state: HTTP on 127.0.0.1 ──► engine  (loop, chats, work queue, model
                   │                                                       scheduler, sandboxes, git)
                   └─ /desktop, web UI relay, sandbox console ─ proxied ─┘   owns every write to data/
```

Why: a restart to update Loopsmith (or the UI) no longer kills a running build; RecipeManager lost 39 runs that
way. The engine can run on the GPU machine and the web server anywhere. The UI's contract becomes the web server's
alone, and the engine can change underneath it.

- **The engine is the only writer.** It owns `data/` (projects, events, sessions, settings) and keeps writing
  files atomically (temp file + rename, as `store.save` does). `store.mutate`'s lock is per process, so no second
  process may write.
- **Reads come from the files.** The 46 GET routes read project.json, the event and session logs and the usage
  files directly, read-only (`core/jsonl` already skips a damaged last line). No query API to keep in step with the
  UI's needs. What is only in the engine's memory (the work queue, live model calls, lanes in progress, resources,
  model servers) comes from the engine's `GET /state/...`.
- **Writes are commands.** The 73 POST routes become commands to the engine: `POST /commands/{name}` with the
  project id and the body, validated there, answered with `{ok, error}` or the object the route returns today.
  The web server never changes a file itself.
- **Live connections are proxied**: `/desktop/{pid}`, the web UI relay (SANDBOX_WEB_PORT) and the sandbox console
  go to the engine, which holds the sandboxes.
- **Engine down**: reads keep working (the UI shows the last state); commands answer 503 "engine not running",
  which the UI shows as an error as it does for any failed request today.
- **Security**: the engine listens on 127.0.0.1 by default; a remote engine needs a shared token (setting) on
  every request.
- Settings: `config.FIELDS` stays the single declaration; the web server renders the Settings page from the
  engine's `GET /state/settings`, and a change is a command.

## 5. Domain model

```
Requirement  REQ-1           title, description, criteria[] (from the user, the chats, the Realist)
  Criterion  REQ-1.3         text, stable id, feature, check result, verdict (cached by code hash)
Feature      F2              goal, criteria[], after[]
  Ticket     TKT-12          a node of the feature's tree: a parent groups, a leaf is built
    Leaf                     criteria (1-3), files (<= 3 + tests), interface, done_when tests, tier
Check        REQ-1 check     one command per requirement; results per criterion read from its output
Run          R-481           one agent execution: role, tier, model, ticket, budget, outcome, tokens, time
```

- **Stable criterion ids.** `acceptance_criteria` stays a list of strings for every reader; `criteria_ids` sits
  next to it. When criteria are set again, an unchanged text keeps its id, a changed or new one gets the next free
  number, a number is never reused. A changed criterion is a new criterion.
- **Ticket state machine** (harness-architecture §5.1): one transition table owns every status change; illegal
  transitions raise. Budgets only count up (§5.2); a grant by the user is recorded as one.

## 6. The loop

```
requirements ─► PLAN (strong) ─► per feature: SPEC (strong) ─► per leaf: BUILD (small → big)
                                                               └► GATE (code)
                          per parent: REVIEW (strong) ◄────────┘
              per feature: ACCEPT (code + review of changed criteria) ─► merge ─► next feature / delivery
```

**PLAN** (Architect, strong model, one call + validation by code): stack, contract, commands, features with
their criteria. Code checks: every criterion in exactly one feature, order by `after`, commands tried out
(plancheck, plan_repair as today). The acceptance tests are written here, per criterion (below).

**SPEC** (Scrum Master, strong model, per feature): the tree of the feature. `create_ticket` refuses a leaf over
its limits with how to split; code checks that every criterion of the feature is delivered by exactly one leaf
and that no title repeats. A leaf's `interface` is copied from the contract; its `done_when` names unit tests
(`path::name`) that the leaf writes itself, first.

**BUILD** (worker, per leaf): context bundle by code: the leaf, its files in full, its interface, its criteria
in full, one line per other requirement, the directories of its files. Target under 8 k tokens at the start;
`read_file` of a file already in the bundle returns "already in your context". Step budget per run: 40 (a leaf
that needs more is too big: split_ticket). Tools as today; run_checks and the contradiction rule (ef74868) stay.

**GATE** (code, at the worker's finish): the leaf's done_when tests, the unit tests and the run gate it owes, the
check results of the criteria in scope, no backup copies. Refusals label whose a failure is (since ef74868). No
model call.

**REVIEW** (strong model, per parent, when all its leaves are done): the reviewer on the criteria the parent
completes that no check covers fully, and the ticket review against the parent's description. A finding becomes a
new leaf under the parent, specified by the Scrum Master from the finding (so the small model again gets a spec),
or reopens the leaf whose files it names.

**ACCEPT** (per feature): every criterion of the feature and of the features before, by their check results; the
reviewer only for criteria whose delivering files changed since their verdict. A failing criterion reopens the leaf
that delivers it, in that criterion's own feature, never a ticket of a later one.

### Checks per criterion

- The acceptance-tests skill writes one test per criterion, named with its id: `REQ-1.3 imports a recipe from a
  PDF` (TAP, node --test) or `test_REQ_1_3_imports_pdf` (pytest, run with `-rA`). One command per requirement.
- `criteria_results(output)` reads TAP and pytest lines. Verdict on a set of criteria in scope: PASS when every one
  was found and passed; a criterion missing from the output fails (crash, import error); failures out of scope
  are ignored. An output that names no criterion: the exit code decides.
- So REQ-1's web-import tests may fail all through F1–F5: they are F6's, and nobody sees them before F6.

## 7. Models

| Group | Who | Model on the RecipeManager hardware |
|---|---|---|
| planning | Architect, Scrum Master, plan repair | strongest available (cloud via the anthropic provider, else the 30B) |
| review | reviewer, ticket review, verifier, supervisor | same as planning |
| builder | escalated leaves, fixes, merges, devops | qwen3-coder-30b |
| leaf | leaf builds | a 7–8 B coder at Q4, 32 k context, fully on the GPU, 2 slots |

- **Escalation ladder per leaf** (each step once, in this order): run on `leaf` → run on `leaf` with the failure
  → run on `builder` → supervisor diagnosis (split / environment / plan / needs_user) → the user. Contradictions
  and needs_user skip the model steps: a stronger model does not settle a conflict between requirements.
- **No progress ends a run**: two refused finishes with the same failure keys, or 15 steps without a file change
  or a new test result, end the run as a failure with what it found (it goes up the ladder).
- **One GPU, one resident model.** The leaf model stays on the GPU; the 30B and the judges are elsewhere (cloud,
  the Mac at .79 if it has 32 GB+, or a model switcher such as llama-swap on the same machine). The scheduler
  prefers the resident model: it batches escalated leaves and reviews instead of switching per call, and runs
  leaves of different lanes on the leaf model's two slots side by side.
- **Routing is checked**: the Models page warns about a role group whose model no worker serves (in RecipeManager
  the `ask,review` worker got 4 calls, most likely because MODEL_REVIEW was unset).

## 8. Restart-safe

- The work queue and every run's state are on disk; on start the engine takes up the queued and running work by
  itself (no "Continue" needed after a night off).
- A run that was cut off is retried from its leaf's last commit, and does not count against the leaf's budget.
- Leaves are short (target: minutes), so what a cut-off costs is small.

## 9. Code layout

```
app/web/        the web process: main.py (UI files, routes with unchanged paths), views.py (files and engine
                state → the UI's JSON shapes), engine client, proxies; imports only core (config, read-only store)
app/static/     unchanged
app/engine/     the engine process: main.py (command and state API), the loop: plan.py, spec.py, build.py, gate.py, review.py, accept.py, scheduler.py (model tiers,
                batching, escalation), resume.py
app/domain/     requirements + criteria ids, features, tickets (state machine, budgets), runs, checks
                (criteria_results), metrics
app/agents/     roles on the base agent as today (skills, tools, permissions); context bundles in agents/context.py
app/workspace/, app/core/, app/chat/, app/skills/   as today
```

`api/` becomes `web/`; `loop/` and `project/` are folded into `engine/` and `domain/`; old modules go once their
routes are served by the new engine. The web process never imports engine, domain, agents, chat or workspace: an
import test keeps it that way.

## 10. Existing projects

Requirements, stories, concept, notes, mockups and the repo are kept. Plans and tickets are not migrated: an
existing project starts again at PLAN, with its code as the existing codebase (groundwork mode). RecipeManager
would be planned again from its 11 requirements on top of what it has.

## 11. Build order

Each step ships, keeps the suite and the mock run green, and is measured.

1. **Contract tests** for the API the UI reads (recorded from a mock run).
2. **Split web and engine** on today's code: reads from files, commands and live state through the engine, the
   proxies, the run instructions for two processes. Nothing else changes, so the contract tests prove the split.
3. **Domain**: criteria ids, ticket state machine and budgets, runs and metrics.
4. **Checks per criterion**: acceptance tests per criterion, `criteria_results`, scope by criteria in gate,
   review and accept. (Alone this ends the REQ-1 failures in later features.)
5. **Engine**: plan → spec → build → gate → review → accept, with leaves and context bundles, behind
   `ENGINE=new` per project; the old loop stays until the new one has delivered a real project.
6. **Scheduler**: model groups, escalation ladder, no-progress rule, resident-model batching, two leaf slots.
7. **Resume** after restarts (the engine's; the web server needs none).
8. Remove the old loop and its modules.

## 12. How we know it works

On the same hardware, against RecipeManager: total time per feature; model calls and prompt tokens per leaf
(target: prompt tokens per call halved); refused finishes (target: under 25 %); criteria failing in a later feature
(target: none); share of leaves the small model finishes without escalation (under ~70 %: the leaf tier does not
pay, keep MODEL_LEAF empty). Whether a 7–8 B model is good enough for leaves is the one open question; step 6
answers it with numbers before it becomes a default.
