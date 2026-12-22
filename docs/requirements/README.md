# Requirements

Status: this is how Loopsmith builds a Python project it starts itself. What of it is built, and what is not yet,
is in "What exists".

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
skeleton (the architecture, F0), one per requirement only a reviewer can judge. This runs inside the feature loop;
the story's acceptance tests, gates, attack and delivery are unchanged, and what they find after the stubs are filled
goes to workers as tickets. Such stories run one at a time.

The loop builds from the files (`app/project/filed.py`). A story whose requirements the user all agreed is a feature
of its own, in the order the stories were agreed; each of its requirement files is a requirement of the project (its
sentence the description, its examples the acceptance criteria), and keeps the handle the loop names it by (`REQ-7`)
for as long as the file is there. Nothing is built from a draft: a build with only drafts is refused with what to
agree. The user agrees on the Requirements page (or `POST .../requirement-files/agree`, `.../systems/agree`); a
story agreed while the loop runs is a feature at the next iteration boundary. A requirement whose sentence or
examples changed loses its check and its story is designed again; one that is a draft again is no requirement any
more. When a requirement passed, code writes `status: done` into its file, with the feature's merge.

The system files are read too (`app/project/system_files.py`): `@architect` saves them only in their format and
only as drafts, the Architect's plan is told to keep to the agreed ones, and the designer runs once per agreed
system for a story of files, from the system file and the story's folder, and links entry points to
`<story>/<name>`. A project built only from files does not start while it has system files and none is agreed.

Two things stand in for what is not built. A project without system files is designed from the Architect's plan
(stack, layout, contract). And a project that has requirements from before the files (`project.json`) keeps them:
the files add to them, story by story. An agreed story takes the place of what it was written from: the story and
the requirements from before whose title gives the folder's name (`Plan weekly meals`, `plan-weekly-meals`), and a
requirement all of whose stories went this way. The feature that built them keeps what it did; the story becomes a
feature of its own and is designed into the code that exists.

The designer's finish is refused while its design is no contract: a function it added has a body of more than five
lines, a requirement it was given has no entry point, or an entry point is no function. What it still implemented
after that is emptied by code and filled by a builder like any stub.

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
| Contract lines above a function: reading them, in any language | `app/workspace/contracts.py` |
| Holding a body to them while its tests run: the watcher per language, and judging its report | `app/workspace/watchers/<language>/` (Python: a pytest plugin), `app/workspace/contractwatch.py` |
| The stub plan: states, order, entry points, measures | `app/project/stub_plan.py` |
| The ladder, disputes, the Reviewer's verdict | `app/loop/stubfill.py` |
| A story built from stubs, in the feature loop | `app/loop/stubstory.py` |
| Requirement files and system files: format, reading, agreeing | `app/project/requirement_files.py`, `app/project/system_files.py` |
| The files as the loop's requirements, stories and features | `app/project/filed.py` |
| Listing and agreeing, for the Requirements page | `app/api/requirement_files.py`, `app/static/reqfiles.js` |

Once a project has stubs, the agents on its tickets follow the design too (`agents.md`): a worker gets the stubs
with its task (skill `designed-code`), cannot split its ticket, and disputes a signature or a stub's test instead of
changing it; the finish gate refuses a ticket that removed a stub, changed a signature or broke a filled stub's
tests; the ticket QA judge is asked only when a ticket changed more than Python code. Supervisor and Merger run only
for tickets, which are the fallback there; the Architect still writes one plan, not system files.

A chat addresses the two authors as `@requirements` and `@architect`. What `@requirements` saves is checked at
the save (`app/project/requirement_files.py`): the header, title and file name, one sentence, one to five examples
with `→`, `status: draft`, and a story's `story.md` before its first requirement. Not built yet: the New project
page still drafts requirements into `project.json` instead of opening the `@requirements` chat; a requirement
cannot be renamed (the path is its identity: a renamed file is a new requirement); the layers and `Talks to` of a
system file are not held against the stubs by code; stubs are filled one at a time; the Reviewer of bodies
(`BodyReviewer`) is not called (today's Reviewer still judges each requirement).

Contract lines (`contracts.md`): built for Python. A design is refused over a line that is no contract, a `Calls:` line in a
new stub's docstring and a refusal a requirement asks for that no line states; a stub's test is refused when it
expects a refusal no line states; the gate fails a body that calls or refuses what its lines do not say. A stub
without contract lines is held to none. Not built: a watcher for another language, the report that a story's
contracts were not watched, and showing the lines on the Requirements page. Not measured yet on the instance.

Not built: the check of a system file's format, agreeing and renaming a requirement, the stub rules of a system
file (layers, `Talks to`), TypeScript stubs, the gates and the order of stories, filling stubs side by side through
the work queue, the Requirements page, and the measures per kind of run. The stub path has only run with the mock
model, so nothing is measured yet.
