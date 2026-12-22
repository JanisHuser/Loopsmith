---
title: Find the cause when a ticket keeps failing
status: draft
---
A ticket that fails repeatedly for the same reason gets a diagnosis before its next run.

## Examples
- three runs fail on the same test → a read-only run names the cause and the plan, the next run starts with both
- it fails on the same reason after the diagnosis → it waits for the user
- the cause is a wrong command of the project → that command is corrected, not the code
