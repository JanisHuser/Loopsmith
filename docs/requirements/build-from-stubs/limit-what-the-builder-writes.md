---
title: Limit what the builder writes
status: draft
---
A builder run changes the body of its stub and nothing else.

## Examples
- the answer changes the stub's parameters → undone, the builder is told to dispute
- a run with tools writes to another stub's file → refused, its own stub named
- a run with tools edits a locked test → refused, the dispute of a test named
- a run with tools edits a requirement file → refused
- a worker on a ticket changes git's state in its shell (checkout, reset, stash) → refused, undo_changes named
