# How Loopsmith works, and why

What Loopsmith must do is in `docs/requirements/`, one file per requirement. This file holds what a requirement cannot:
how the parts fit together, what was decided and for which reason, and what is still open. A rule that code checks is a
requirement and is not repeated here.

## The idea

The big model decides, the small model fills in, code checks. A big model describes the software as typed functions
with empty bodies. A small, fast model writes one body per call. Whatever a command can decide, no model is asked.

One loop builds every project, new or cloned, in any language:

```
requirement files ─ agreed by the user ─► plan (once) ─► F0 skeleton ─► story 1 ─► story 2 ─► … ─► last check
                                                                          │
   design ─► locked tests ─► fill the stubs ─► tickets for the rest ─► gates ─► attack ─► development branch ─► remote
```

1. **Requirements.** `@requirements` writes them with the user, as files. Only the user agrees. A story is built once
   every requirement in it is agreed; stories are built one after another, in the order they were agreed.
2. **Plan.** One call of the Architect: stack, layout, contract, the commands for setup, test and run. Code tries the
   commands and has them corrected before anyone builds on them.
3. **F0**, the first ticket: the skeleton of a new project, or the check that a cloned one works.
4. **Design.** The Designer writes the stubs of the story into the code: signatures, types, docstrings and contract
   lines. Code refuses a design with gaps.
5. **Tests.** The Verifier writes a locked test for every stub and one for every requirement, before the code exists.
   A test that passes on an empty stub proves nothing and is not taken.
6. **Fill.** Stubs are filled one at a time, a stub after the stubs it calls. A stub that fails climbs the ladder.
7. **Tickets.** What no stub can stand for: the skeleton, a requirement only a judge can check, every requirement of a
   language whose stubs cannot be read, and what a gate finds later. Code makes them, no model plans them.
8. **Gates** of the story: its requirements and those of the stories before, the test suite, the running app. Then the
   attack. What fails goes back to a worker, at most `FEATURE_MAX_ITERATIONS` rounds; then it waits for the user.
9. **Delivery.** The story's branch is merged into `development`, and that is pushed.

After the last story the whole project is checked once more.

## Who does what

| Run | Setting for its model | Kind | May write |
|---|---|---|---|
| Requirements (`@requirements`) | `MODEL_REQUIREMENTS` | chat | requirement and story files, as drafts |
| System architect (`@architect`) | `MODEL_PLANNING` | chat | system files, as drafts |
| Architect | `MODEL_PLANNING` | one call | the plan |
| Designer | `MODEL_PLANNING` | tools | stubs |
| Verifier | `MODEL_TESTS` | tools | locked tests |
| Stub filler | `MODEL_LEAF` | one call, no tools | one body; code puts it into the file |
| Builder | `MODEL_BUILDER` | tools | the code of its ticket, or the body of its stub |
| Reviewer, QA, Supervisor | `MODEL_REVIEW` | tools, read-only | nothing |
| Exploiter, ExploitJudge | `MODEL_REVIEW` | tools, in the arena | exploit scripts |
| DevOps, Merger | `MODEL_BUILDER` | tools | playbooks; conflicted files |

A setting that is empty means the default model, `LLM_MODEL`. What a run may write is a rule in `app/agents/access.py`
that `ToolBox` enforces. A skill (`app/skills/`) gives knowledge, never a permission.

## Stubs and contracts

A stub is a function with a complete signature, a docstring and an empty body. What a signature cannot say stands in
comment lines directly above it:

```python
# @serves manage-recipes/create-a-recipe
# @calls RecipeService.create_recipe
# @refuses 400 when the name is empty
@router.post("/", status_code=201)
async def create_recipe(recipe: Recipe) -> Recipe:
    """Store the recipe and return it with its new id."""
    raise NotImplementedError
```

| Line | States | Read by |
|---|---|---|
| `@serves` | the requirements an entry point serves | the stub plan's links, the design gate, a rename |
| `@calls` | the project's functions the body may call | the order of filling, the watcher |
| `@refuses` | what the caller gets, and when | the Verifier, the check of its tests, the watcher |

The signature and these lines belong to the Designer, the test to the Verifier, the body to whoever fills the stub. Each
can be disputed with its owner, and changed by nobody else. While the tests of a stub run, a pytest plugin watches what
the body calls and what leaves it as an exception.

A stub's state changes along one table (`app/project/stub_plan.py`):

```
unfilled → filled      its gate passed: its own tests, the typecheck, the contract lines
unfilled → blocked     it calls a stub that is not filled yet
blocked  → unfilled    every stub it calls is filled
unfilled → disputed    its signature or a test is said to be wrong
disputed → unfilled    decided: changed, or kept with a reason
filled   → unfilled    its signature or one it calls changed, or its gate fails later
```

The ladder, each step once: one call; a second call with what failed; the big model; a run with tools; a dispute; the
user. Failing never sets the step back. It starts over when the user goes on with the story, or when the design of a later
story changes the stub: that is new work, with a new locked test.

The plan of the stubs is that of one workspace at a time. What the design of an unfinished story did (its stubs, its entry
points, what it changed about earlier stubs) is set aside while another story is built, and comes back with it.

## System files

`docs/architecture/<system>.md`, written by `@architect`, agreed by the user. It holds what the code cannot show.

```markdown
---
title: Recipe API
status: agreed
---
Stores recipes and scales their quantities.

## Stack
Python, FastAPI, SQLite

## Talks to
- recipe-app: HTTP, JSON
- mailgun (external): HTTPS

## Layers
- api
- domain
- storage
```

`Talks to` and `Layers` are left out where there is nothing to say. Packages that import each other are one layer, on one
line. A project without system files is designed from the Architect's plan.

## Processes and data

The **engine** (`app/main.py`) runs the loop, the chats, the sandboxes and git, and is the only writer of `data/`. The
**web process** (`app/web/`) serves the pages and the reads, and forwards the rest, so the pages can restart while a build
goes on. The engine alone is all of Loopsmith in one process.

Inside a project everything durable is in its repository: requirements, systems, plan, decisions, tickets, chats,
locked tests, reports. `data/projects/<id>/` holds the clones of stories in work, the log and the usage.

A story is built in a clone and a sandbox of its own, on the branch `loopsmith-ai/feature-<n>/<story>`. A skipped or
unfinished story never reaches `development`.

## Decisions

| Decision | Reason |
|---|---|
| One loop for new and cloned projects, in every language | Two loops doubled every rule. In code that was there before, only what a design names becomes a stub; where stubs cannot be read, each requirement is one ticket. |
| Stories one after another | Side by side they needed planning ahead, locks and a merge agent at every turn, and shared one GPU anyway. |
| A story is a feature; nothing in between | Epics, sprints, change requests and queued edits said the same thing in other files. A change is a changed requirement file. |
| Requirements only in their files | Two copies were written again at every save, in `project.json` and in `.loopsmith/`. The project follows the files at every look (`app/project/filed.py`). |
| Comment lines, not decorators or docstring prose | A decorator needs a module in every built project. A tagged comment costs nothing at run time, and one parser reads it in every language. |
| No runtime library, no assertions in bodies | Every built project would depend on Loopsmith. Pre- and postconditions are cases of the locked tests. |
| Tickets are made by code | A planning model made twins and tickets that did two things; the stubs already are the pieces. |
| The gates run once per story, not per stub | A stub's own gate takes seconds, the whole suite minutes. |
| The loop's budgets only count up | Every counter that was reset by another path let a ticket fail forever. A new budget is a recorded grant. |
| An exploit counts only when Loopsmith's own run of it works | A model claims break-ins that are none. |
| The access key on every request, the sandbox a choice at the start | Whoever controls Loopsmith controls Docker on the host. A request that could switch the sandbox off would be the way out of it. |
| Python first for stubs | Stubs must be read and written reliably. The contract lines are read in any language already. |

What was measured on the way, with real models (Qwen3-Coder 30B and an 8B, December 2026):

- Prompt reading was the cost of the old loop: 435 M tokens read for 3.3 M written, 44 of 59 hours in 16 200 builder
  calls. That is why a body is one call with a fixed prefix.
- The stub filler went from 70 % to 96 % of the benchmark's tasks with four changes: the expectations listed before the
  body, the stub last in the prompt, whole comparisons in the gate's output, and the reason asked for before a retry
  (`benchmarks/results/README.md`).
- A designer that is not held to it implements small functions itself or leaves service functions out. Both are refused
  at its finish now.

v2 as a whole has no numbers yet. The Usage page shows them per story: stubs per minute, the step each was filled at,
requirements per hour, time per kind of run.

## Open

- **Stubs side by side.** Independent stubs could be filled at the same time (requirement
  `build-from-stubs/fill-independent-stubs-side-by-side`). Not built: their tests share one sandbox and its files, and a run
  with tools undoes what others changed meanwhile. To be measured before it is built.
- **TypeScript stubs.** The contract lines are read, the functions and their empty bodies are not.
- **`Talks to`** is not held against the code: a call to another system looks like any other call.
- **What cannot be written as `given → result`** (a look, a feeling of speed) keeps a judge.
- **Terraform.** Sandboxes are made with Terraform when it is installed, else with the Docker SDK. Both make the same local
  container; without a second place to run sandboxes, one of the two is enough.
- Three agents start loop work from inside a tool (`agents/honeypot.py`, `agents/judge.py`, `agents/chat.py`) and import the
  loop there. That breaks the layers of `docs/architecture/loopsmith.md`; the tools could move into the loop.
