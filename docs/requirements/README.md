# Requirements (proposal)

Status: proposal. The harness exists in code and is tested, but the loop does not call it yet: see "What exists".

What Loopsmith must become is in this folder: a folder per story, a file per requirement. People and agents read
and write the same files. `docs/architecture/` holds only the system files.

The files beside this one hold what a requirement file cannot: the reasons, the formats, the decisions and the
open questions. A file directly in this folder is never a requirement; only folders are stories.

| File | Holds |
|---|---|
| `requirement-files.md` | the format of a requirement, its statuses |
| `story-files.md` | the format of a story, how its status is derived |
| `system-files.md` | the format of a system file, who writes what |
| `contracts.md` | what a contract is, who owns which part, what was decided |
| `harness.md` | the runs, the leaf builder, a stub's states, what is measured |
| `agents.md` | what changes for today's agents, where the code goes |
| `open.md` | what is not decided yet |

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

## What exists

Built and tested. A Python project Loopsmith starts itself is built from stubs, and there is no switch for it: the
designer writes a story's stubs, the Verifier a locked test per stub, each stub climbs the ladder. The Scrum Master
plans nothing in such a project. Where no stub can stand for the work, code makes the ticket: one for the project's
skeleton (the architecture, F0), one per requirement only a reviewer can judge. This runs inside the feature loop, on
today's requirements (`project.json`, not files) and the Architect's plan (not system files); the story's acceptance
tests, gates, attack and delivery are unchanged, and what they find after the stubs are filled goes to workers as
tickets. Such stories run one at a time.

A project that began with the ticket loop and is Python goes on from stubs: for each story not finished, the tickets
the Scrum Master planned and nobody started are cancelled with the reason, and the designer designs what the story
still lacks into the code that exists. Tickets that are done or in work stay.

The ticket loop with its Scrum Master is left for two cases: a project with code that existed before (cloned or
forked: it has no contracts), and a project in another language (stubs are read from Python only; TypeScript is
decided, not built).

| Part | Where |
|---|---|
| The skills of the new runs | `app/skills/`: `requirement-files`, `systems`, `design-stubs`, `contract-tests`, `fill-stub`, `repair-stub`, `disputed-signature`, `disputed-test`, `review-bodies` |
| Their agents, and what each may write | `app/agents/`: `authors.py`, `designer.py`, `stubs.py`, `ContractVerifier`, `BodyReviewer`, `access.py` |
| Reading stubs from the code, putting a body into a file | `app/workspace/stubs.py` |
| The gate of one stub | `app/workspace/stubgate.py` |
| The stub plan: states, order, entry points, measures | `app/project/stub_plan.py` |
| The ladder, disputes, the Reviewer's verdict | `app/loop/stubfill.py` |
| A story built from stubs, in the feature loop | `app/loop/stubstory.py` |

Once a project has stubs, the agents on its tickets follow the design too (`agents.md`): a worker gets the stubs
with its task (skill `designed-code`), cannot split its ticket, and disputes a signature or a stub's test instead of
changing it; the finish gate refuses a ticket that removed a stub, changed a signature or broke a filled stub's
tests; the ticket QA judge is asked only when a ticket changed more than Python code. Supervisor and Merger run only
for tickets, which are the fallback there; the Architect still writes one plan, not system files.

A chat addresses the two authors as `@requirements` and `@architect`. What `@requirements` saves is checked at
the save (`app/project/requirement_files.py`): the header, title and file name, one sentence, one to five examples
with `→`, `status: draft`, and a story's `story.md` before its first requirement. The loop does not read these files
yet: it builds from `project.json`. Not called by the loop yet: the Reviewer of bodies (`BodyReviewer`; today's
Reviewer still judges each requirement).

Not built: the check of a system file's format, agreeing and renaming a requirement, the stub rules of a system
file (layers, `Talks to`), TypeScript stubs, the gates and the order of stories, filling stubs side by side through
the work queue, the Requirements page, and the measures per kind of run. The stub path has only run with the mock
model, so nothing is measured yet.
