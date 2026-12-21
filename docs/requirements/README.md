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

Built and tested, for Python projects, and not called by the loop yet:

| Part | Where |
|---|---|
| The skills of the new runs | `app/skills/`: `requirement-files`, `systems`, `design-stubs`, `contract-tests`, `fill-stub`, `repair-stub`, `disputed-signature`, `disputed-test`, `review-bodies` |
| Their agents, and what each may write | `app/agents/`: `authors.py`, `designer.py`, `stubs.py`, `ContractVerifier`, `BodyReviewer`, `access.py` |
| Reading stubs from the code, putting a body into a file | `app/workspace/stubs.py` |
| The gate of one stub | `app/workspace/stubgate.py` |
| The stub plan: states, order, entry points, measures | `app/project/stub_plan.py` |
| The ladder, disputes, the Reviewer's verdict | `app/loop/stubfill.py` |

Not built: the checks of the three file formats, agreeing and renaming a requirement, the stub rules of a system
file (layers, `Talks to`), TypeScript stubs, the gates and the order of stories, filling stubs side by side through
the work queue, the Requirements page, and the measures per kind of run. No project runs on it, so nothing is
measured yet.
