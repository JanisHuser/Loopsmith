# Requirements

What Loopsmith does, and nothing twice: a folder per story, a file per requirement. Loopsmith reads and writes the same
format in the projects it builds. Files directly in this folder are never requirements. How the parts work, and why, is in
`docs/design.md`.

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

- The path is the identity; there are no ids. The file is named after its title.
- One sentence says one behaviour. One to five examples, `given → result`, are the acceptance conditions: what no example
  states is not required.
- It names no technology and no function. An example stands in one requirement only.

| Status | Means | Set by |
|---|---|---|
| `draft` | nothing is built from it | the agent |
| `agreed` | it may be built | the user |
| `done` | its locked test passes and the Reviewer agrees | code |

## A story

`story.md` in the folder: a title, and one sentence that says who wants what, and why. A story is what gets delivered. Its
status is derived: `draft` while a requirement is one, `agreed` when none is, `done` when all are.

## Loopsmith's own

All requirements here are `draft`: only the user agrees. They describe v2 (branch `cleanup`). Code for all of them exists
except where this list says otherwise.

| Requirement | State |
|---|---|
| `build-from-stubs/fill-independent-stubs-side-by-side` | not built: stubs are filled one at a time |
| `see-whether-a-change-helped/*` | built, never seen with a real run of v2 |
| `keep-strangers-out/run-sandboxes-without-special-rights` | the limit of processes is set through the Docker API; not tried against a real Docker yet |

Left out on purpose, because v2 no longer has it: epics and a product concept, change requests and queued edits, approvals
between the steps, planning ahead, stories side by side, tickets with sub-tasks and dependencies, a planning agent for tickets,
the second loop for cloned projects, requirements inside `project.json`.
