---
title: Rename without breaking references
status: draft
---
A rename changes the file and every reference to it in one step.

## Examples
- `scale-a-recipe`, named in one `@serves` line, is renamed to `scale-quantities` → the file and that line carry the new name, its status and its locked test stay
- a story is renamed → its folder, and every line that names one of its requirements
- a build runs → refused: a story in work has a copy of the files
- a rename to a name that exists in the story → refused, nothing changed
