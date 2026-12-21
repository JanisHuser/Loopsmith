# Story files (proposal)

Status: proposal, nothing implemented. Part of the architecture change, see `requirement-files.md`.

A story is a folder of requirements and one file that says who it is for.

## The file

`docs/requirements/cook-for-more-people/story.md`

```markdown
---
title: Cook for more people
---
A cook with guests wants the quantities for any number of servings, without doing the arithmetic.
```

## Rules

- The folder is the identity: `cook-for-more-people`. Folder name and title are the same name.
- The header holds the title, nothing else.
- The body is one sentence: who wants what, and why.
- No examples. What is checked lives in the story's requirements.
- A folder without `story.md` is refused. So is a requirement outside a story folder.

## Status

Not in the file. Code derives it from the story's requirements:

| Status | When |
|---|---|
| `draft` | at least one requirement is a draft, or there is none |
| `agreed` | every requirement is agreed or done |
| `done` | every requirement is done, and the story's gates passed |

## A story is what gets delivered

- One story is one lane and one branch. This replaces the feature.
- Its gates run once, when its requirements are done: the full test suite, Run, the attack.
- Only an agreed story is planned and built.
- Stories run one after another. Code takes the order from the stubs: a story whose stubs another story calls
  comes first.

## Open

- A requirement that two stories need. It has one folder; does the second story link to it, or is it a story of
  its own?
- Work that serves no story (setup, the project's skeleton).
