# File formats (proposal)

Status: proposal, nothing implemented. Part of the architecture change, see `README.md`.

A requirement, a story and a system are one markdown file each. The rules that code checks are requirements:
`define-requirements-with-an-agent/` and `describe-the-systems/`.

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
