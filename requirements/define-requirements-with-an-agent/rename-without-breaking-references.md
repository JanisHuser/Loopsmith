---
title: Rename without breaking references
status: draft
---
A rename changes the file and every reference to it in one step.

## Examples
- `scale-a-recipe`, named by one entry point and one locked test, is renamed to `scale-quantities` → the file, the entry point's link and the test's path carry the new name
- a rename to a name that exists in the story → refused, nothing changed
- a save with a link to a file that does not exist → refused, the link named
