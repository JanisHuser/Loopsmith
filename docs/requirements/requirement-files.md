# Requirement files (proposal)

Status: proposal, nothing implemented. Part of the architecture change, see `README.md`.

A requirement is one markdown file. The rules that code checks are requirements, in
`define-requirements-with-an-agent/`.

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
