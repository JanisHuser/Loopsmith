# Requirement files (proposal)

Status: proposal, nothing implemented. Part of the architecture change, see `contract-architecture.md`.

A requirement is one markdown file. People and agents read and write the same file.

## The file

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

## Rules

- The path is the identity. No ids, no GUIDs: everything refers to `cook-for-more-people/scale-a-recipe`.
- The folder is the story. A requirement belongs to exactly one.
- The name says what the requirement is for. File name and title are the same name.
- The header holds the title and the status, nothing else.
- The body is the statement, one sentence, and the examples. No heading of its own.
- One behaviour per sentence. Code cannot check that: it is the agent's rule, and the user's when agreeing.
- One to five examples, one line each: `given → result`. A sixth means the requirement is two: split it.
- The examples are binding: they are the acceptance conditions, not illustrations. What no example states is not
  required.
- No other sections.

## Status

| Status | Meaning | Set by |
|---|---|---|
| `draft` | still being worked out; nothing is built from it | the agent |
| `agreed` | the user accepted it; it may be planned and built | the user |
| `done` | its locked test passes and the Reviewer agrees | code |

Only code sets `done`. A change to the statement or the examples of an agreed or done requirement sets it back to
`draft`; a rename does not.

## Who writes it

An agent writes requirements with the user, through a tool. Code checks every save and refuses a file that breaks
a rule, saying what to fix. Too much text is refused like a malformed file.

The builder can read the files, never change them.

## Renaming

A path that is the identity must not break its references. Moving a requirement to another story is a rename too.

- every save checks all references; one that points to a file that does not exist is refused;
- a rename goes through a tool that updates every reference in the same step, all or none.

## Requirements and contracts

- The examples are the contract's conditions. The Verifier reads them as prose and writes the locked test
  (`acceptance/cook-for-more-people/scale-a-recipe`). Examples stay plain language; code does not generate tests
  from them.
- The locked test has one case per example line. Code refuses a test that skips one.
- Signatures are not in the file. They live in the code, as stubs.
- A requirement names no system and no technology. Architecture has its own files, see `architecture-files.md`.
- The designer names, for each entry point (endpoint, command, public function), the requirements it serves. What
  an entry point calls serves the same requirements; code derives that.
- A requirement without an entry point, and a stub no entry point reaches, are both refused.
- The Requirements page shows each requirement with its signatures and their state. Apart from the status, nothing
  derived is written into the file.

## Open

- A requirement whose result cannot be written as `given → result` (a look, a feeling of speed).
