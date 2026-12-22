---
title: Hold a body to its refusals while its tests run
status: draft
---
A stub's gate fails when its body, while its tests run, refuses with something its `@refuses` lines do not state.

## Examples
- the body raises `ValueError` and `# @refuses ValueError when servings is below 1` stands above it → the gate passes
- a `KeyError` leaves the body and no `@refuses` line states it → the gate fails, the exception and its line in the body named
- the body raises an HTTP error with status 404 and the stub states `# @refuses 404 when no recipe has the id` → counted as stated
- the body raises an exception and catches it itself → not counted
- an exception leaves the body that comes from a function it calls, and that function states it → not counted against the body
