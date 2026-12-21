# Requirements (proposal)

Status: proposal, nothing implemented.

What Loopsmith must become is in this folder: a folder per story, a file per requirement. People and agents read
and write the same files. This file holds the rest of the proposal: why, the formats, what was decided and what
is open. It is a requirement on Loopsmith too, not a description of what is built; `docs/architecture/` holds
only the system files.

The rules themselves are requirements, and each section names the story they are in:
`define-requirements-with-an-agent/` for the requirement and story files, `deliver-a-story/` for what happens to a
story.

## Problem

The Architect writes one prose contract and a flat task list for the whole project. The small model that builds a
ticket then has to design, find its way around the code and implement, all in one run. Tickets are split late, by
the builder, after it has already struggled.

## Idea

Design moves up to the big model. The small model only fills function bodies.

1. **System architect**: which systems exist, their stack and layers, and how they talk to each other. One file
   per system, in `docs/architecture/`.
2. **Designer** (one run per system): writes the contract as real code: files, classes, signatures, types,
   docstrings, bodies left empty.
3. **Tickets come from the stubs.** One ticket is one unfilled stub. Code does this, no agent.
4. **Builder** fills one stub.
5. **Gate per ticket**: typecheck plus the contract tests. No LLM judge.

Stories: `describe-the-systems`, `design-before-building`, `build-from-stubs`.

## A requirement

`docs/requirements/cook-for-more-people/scale-a-recipe.md`

```markdown
---
title: Scale a recipe
status: agreed
---
Quantities follow the number of servings.

## Examples
- 4 servings, 200 g flour → 6 servings: 300 g flour
- 4 servings → 0 servings: refused
```

- The path is the identity. No ids, no GUIDs: everything refers to `cook-for-more-people/scale-a-recipe`.
- The folder is the story. A requirement belongs to exactly one.
- The name says what the requirement is for. File name and title are the same name.
- The body is the statement, one sentence, and one to five examples, one line each: `given → result`.
- One behaviour per sentence. Code cannot check that: it is the agent's rule, and the user's when agreeing.
- The examples are binding: they are the acceptance conditions, not illustrations. What no example states is not
  required.
- A requirement names no system and no technology, and holds no signature.

| Status | Meaning | Set by |
|---|---|---|
| `draft` | still being worked out; nothing is built from it | the agent |
| `agreed` | the user accepted it; it may be planned and built | the user |
| `done` | its locked test passes and the Reviewer agrees | code |

## A story

`docs/requirements/cook-for-more-people/story.md`

```markdown
---
title: Cook for more people
---
A cook with guests wants the quantities for any number of servings, without doing the arithmetic.
```

- The folder is the identity: `cook-for-more-people`. Folder name and title are the same name.
- The body is one sentence: who wants what, and why. No examples: what is checked lives in the requirements.
- A story is what gets delivered. It replaces the feature.
- The status is not in the file. Code derives it:

| Status | When |
|---|---|
| `draft` | at least one requirement is a draft, or there is none |
| `agreed` | every requirement is agreed or done |
| `done` | every requirement is done, and the story's gates passed |

This `README.md` is the only file here that is neither a story nor a requirement. It holds what a requirement
file cannot: the reasons, the decisions and the open questions.

## A system

`docs/architecture/recipe-api.md`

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

## Layers
- api
- domain
- storage
```

A system file holds what the code cannot show. Everything below that is the stubs.

- The file is named after its system. The path is the identity: `recipe-api`.
- The header holds the title and the status (`draft` or `agreed`).
- The body starts with one sentence: what the system is responsible for.
- `Stack`: one line.
- `Talks to`: one line per other system, `name: how`. A system the project does not build (a hosted API, a model
  server) has no file and is marked: `name (external): how`. Left out when the system calls nobody.
- `Layers`: top to bottom; a layer imports only from layers below it. Packages that import each other are one
  layer, on one line: `- workspace, project, core`. Left out when the system has one module or no code of its own
  (an image, a configuration).
- No signatures, no class lists, no other sections.

| Level | Written by | Lives in | Agreed by |
|---|---|---|---|
| Systems, stack, layers | system architect | `docs/architecture/<system>.md` | the user |
| Files, classes, signatures | designer | the code, as stubs | nobody: code checks them against the file |

A requirement never names a system. An entry point belongs to a system and serves requirements; that link is in
the stub plan.

`docs/architecture/` holds system files and nothing else.

## Contracts

In the language of the project, not in a language of their own:

- strict types (pyright or mypy strict for Python, strict mode for TypeScript);
- tests written against the stubs by the Verifier, before the bodies exist;
- pre- and postconditions as cases in those tests, not as assertions in the body: the body is the builder's.

The signature belongs to the designer, the body to the builder. Code checks the boundary.

Decided:

- Python and TypeScript only at first: Loopsmith has to generate and read stubs reliably.
- Only for projects Loopsmith starts itself. Code that existed before has no contracts: a cloned or forked
  project keeps today's loop, with its Scrum Master, Ticket QA, Merger and Analyst. Two loops live side by side
  until existing code can be given stubs; what they share (sandboxes, gates, the attack, delivery) stays one.
- Not Rattle: a research preview from December 2026, unmaintained, and small models have never seen it. Proofs are
  harder to write than the code they prove.
- Not a Loopsmith runtime library: every built project would depend on it.
- Stories run one after another, in the order they were agreed. A stub that several stories reach is filled by
  the first of them. That is accepted, as long as the leaf builder gets faster.
- The designer does not design the whole project once: it runs again for each story that becomes agreed and adds
  to the stubs that exist.
- A body the leaf cannot write in one reply should have been two stubs: that is a rule for the designer.

Contracts show that code does what its signature promises. Whether the requirement is met, whether the app runs
and whether it can be attacked are still judged as today. The leaf builder sees its tests, so a passed gate does
not show that a body is honest: the Reviewer reads the bodies of a requirement before it is done.

## Runs

The harness is what turns a piece of work into model calls: who runs, on which model, what it may write.

| Run | Model | Kind | May write |
|---|---|---|---|
| Requirements agent | big | chat | requirement and story files |
| System architect | big | chat | system files |
| Designer | big | tools | stubs: files, signatures, types |
| Verifier | big | tools | locked tests |
| Leaf builder | small | one call | one body |
| Reviewer | big | tools, read-only | nothing |
| DevOps, Exploiter | as today | tools | as today |

`ToolBox` enforces the last column. The model per run is a setting, not code.

Stories: `choose-the-model-for-each-run`, `check-every-requirement`.

## The leaf builder

The leaf stops being an agent: one call, no tools. Code builds the prompt, takes the answer and does the rest.

1. Prompt: the skill, the system's signatures, then the stub and its tests. The first two never change within a
   system, so the model server can reuse them.
2. Answer: the body, nothing else.
3. Code splices the body into the file and runs the gate. Code inserts the bodies, so two leaves in one file do not
   conflict.

Tuning, each measured against a baseline: more request slots on the model server, the fixed prompt prefix, no
thinking for small stubs.

## A stub's states

```
unfilled → filled        the gate passed
unfilled → blocked       it calls a stub that is not filled yet; it waits
blocked  → unfilled      every stub it calls is filled
unfilled → disputed      the builder says the signature or a test is wrong
disputed → unfilled      the designer (signature) or the Verifier (test) decided: changed, or kept with a reason
filled   → unfilled      its signature, one it calls or its test changed; its gate fails later; the Reviewer
                         rejects its body
```

One table in code. What a failing stub goes through is the ladder in `stop-repeating-a-failure/`; its six steps
are stated there and nowhere else.

## Agents

| Agent | Change, in projects Loopsmith starts itself |
|---|---|
| Scrum Master (ticket planning) | removed: tickets are derived from the stubs |
| Ticket QA | removed for code tickets; stays for UI tickets |
| Supervisor | fallback only |
| Merger | fallback only (shared files such as route registries) |
| Builder | stays, loses `split-ticket` |
| Architect | becomes system architect and designer |
| Verifier, Reviewer, Exploiter, DevOps, PlanRepair | stay |
| Thinker, Realist, UI designer, Analyst, chats | unchanged |

"Designer" always means the new agent that writes stubs. The agent that draws mockups is the "UI designer", never
the designer; its module `agents/designer.py` becomes `agents/ui_designer.py`.

What was built from the earlier harness proposal stays: providers, one base agent, skills as `SKILL.md` files,
budgets that never reset.

## Where it goes

- `project/`: the stub plan (what stubs exist, which depend on which, which are filled, which entry point serves
  which requirement).
- `agents/`: the designer; the Architect narrowed to systems.
- `workspace/`: reading stubs from the code, the per-ticket gate.
- `loop/`: tickets from the stub plan; `ticket_qa`, `finish_gate`, `supervision` and `fixing` shrink.

## Measuring

Stubs filled per minute is the headline between two harness changes. It rises when stubs get smaller, and today's
loop has no stubs: against today's loop, and whenever the designer changes, the headline is requirements done per
hour, with the tokens per requirement. A harness change is kept only if the numbers get better against a baseline.
The time of a story is shown per kind of run, so that design and test writing are not hidden behind a fast
leaf. First measurement: the recipe manager, with the designer and the derived tickets only.

Story: `see-whether-a-change-helped`.

## Open

- A requirement whose result cannot be written as `given → result` (a look, a feeling of speed).
- A requirement that two stories need. It has one folder; does the second story link to it, or is it a story of
  its own?
- Work that serves no story (setup, the project's skeleton).
- UI work and anything else whose "done" cannot be written as a test keeps an LLM judge. How much of a typical
  project is that?
- Whether the ladder's step 3 and step 4 are in the right order: the big model once, or the small model with tools.
- Each step of the ladder runs once. The earlier text also said a step counts as progress only if the gate's
  failures changed; with single steps that rule changes nothing. Drop it, or let a step repeat while it progresses?
- Whether the Verifier needs the big model.
- Loopsmith's own file states `agents` below `loop` and `chat`, but two modules import upwards inside a tool
  (`agents/chat.py`, `agents/honeypot.py`: tools that start loop work). Loopsmith is existing code, so no check
  runs on it; either these tools move, or the rule allows an import inside a function.
- Two loops side by side is the expensive part of this change. If cloned and forked projects are rare enough,
  dropping them is cheaper than keeping today's loop alive.
- Decisions and their reasons (why SQLite, why three layers) have no place yet in a system file. A file per
  decision is the first thing that would grow long.
- How precise `Talks to` must be: "HTTP, JSON" or the endpoints themselves. The endpoints are stubs already.
