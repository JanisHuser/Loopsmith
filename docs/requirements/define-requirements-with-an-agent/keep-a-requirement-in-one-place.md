---
title: Keep a requirement in one place
status: draft
---
A requirement is written down in its file under docs/requirements/ and nowhere else in the project's repository.

## Examples
- a project is saved → no REQUIREMENTS.md and no requirements.json is written into .loopsmith/
- a project whose .loopsmith/ still holds such a copy is saved → the copy is removed
- a repository with requirement files is cloned as a project → its requirements are those of the files
- a cloned repository holds only the copy an older Loopsmith left → the project starts without requirements
