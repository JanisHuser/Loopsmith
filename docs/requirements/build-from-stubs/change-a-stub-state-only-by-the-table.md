---
title: Change a stub state only by the table
status: draft
---
The state of a stub changes only along the table of allowed changes.

## Examples
- an unfilled stub passes its gate → `filled`
- a change from `blocked` to `filled` → an error, the state stays
- the designer or the Verifier decides a dispute → `unfilled`
- the signature of a filled stub changes → `unfilled`
