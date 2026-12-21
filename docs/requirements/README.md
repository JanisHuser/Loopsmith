# Requirements (proposal)

Status: proposal, nothing implemented. Part of the architecture change; the design is in `docs/architecture/`.

What Loopsmith must do is in this folder, as files: a folder per story, a file per requirement. People and agents
read and write the same files. This file only shows the two formats and what their parts mean. The rules
themselves are requirements: `define-requirements-with-an-agent/` for the files, `deliver-a-story/` for what
happens to a story.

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

This `README.md` is the only file here that is neither a story nor a requirement.

## Open

- A requirement whose result cannot be written as `given → result` (a look, a feeling of speed).
- A requirement that two stories need. It has one folder; does the second story link to it, or is it a story of
  its own?
- Work that serves no story (setup, the project's skeleton).
