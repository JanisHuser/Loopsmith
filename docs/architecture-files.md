# Architecture files (proposal)

Status: proposal, nothing implemented. Part of the architecture change, see `contract-architecture.md`.

Requirements contain no architecture. A system is one markdown file that holds what the code cannot show: what the
system is for, its stack, who it talks to and its layers. Everything below that is the stubs.

## The file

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

## Rules

- The file is named after its system. The path is the identity: `recipe-api`. File name and title are the same
  name.
- The header holds the title and the status (`draft` or `agreed`), nothing else.
- The body starts with one sentence: what the system is responsible for.
- `Stack`: one line.
- `Talks to`: one line per other system, `name: how`. The other system must exist. A system that is not named
  here is not called.
- `Layers`: top to bottom. A layer imports only from layers below it.
- No signatures, no class lists, no other sections.

Code checks every save and refuses a file that breaks a rule, as for requirements.

## Who does what

| Level | Written by | Lives in | Agreed by |
|---|---|---|---|
| Systems, stack, layers | system architect | `docs/architecture/<system>.md` | the user |
| Files, classes, signatures | designer | the code, as stubs | nobody: code checks them against the file |

- The system architect runs for every project. Even one system needs its stack and its layers.
- The designer works inside an agreed system. A stub outside the listed layers, an import upwards, or a call to a
  system that is not under `Talks to` is refused.
- A change to an agreed system file sets it back to `draft`. Nothing is designed from a draft.

## Requirements and systems

A requirement never names a system. An entry point belongs to a system and serves requirements; that link is in
the stub plan, and the Requirements page shows it.

## Open

- Decisions and their reasons (why SQLite, why three layers) have no place yet. A file per decision is the first
  thing that would grow long.
- How precise `Talks to` must be: "HTTP, JSON" or the endpoints themselves. The endpoints are stubs already.
