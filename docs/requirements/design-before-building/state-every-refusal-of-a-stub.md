---
title: State every refusal of a stub
status: draft
---
A stub states each case it refuses in a `@refuses` line, with what the caller gets and when.

## Examples
- a function that refuses 0 servings → `# @refuses ValueError when servings is below 1`
- an endpoint that refuses a recipe without a name → `# @refuses 400 when the name is empty`: the status is part of its contract
- a `@refuses` line without `when` → the design is refused, the stub named
- an entry point serves a requirement with the example "0 servings → refused" and has no `@refuses` line → the design is refused, the requirement and the example named
- a `@refuses` line whose first word is neither a name nor a status → refused
