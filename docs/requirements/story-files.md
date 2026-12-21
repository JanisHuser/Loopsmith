# Story files (proposal)

Status: proposal, nothing implemented. Part of the architecture change, see `README.md`.

A story is a folder of requirements and one file that says who it is for. The rules that code checks are
requirements, in `define-requirements-with-an-agent/` and `deliver-a-story/`.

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
