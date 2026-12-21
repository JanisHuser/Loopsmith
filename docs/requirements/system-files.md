# System files (proposal)

Status: proposal, nothing implemented. Part of the architecture change, see `README.md`.

A system is one markdown file in `docs/architecture/`. The rules that code checks are requirements, in
`describe-the-systems/`.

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
