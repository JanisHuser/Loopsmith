---
title: Run a stub test as it was registered
status: draft
---
The gate of a stub runs its locked test as it was registered, whatever was written in its place since.

## Examples
- in a dispute the Verifier rewrites its test and the registration is refused → the test file is as it was before the dispute
- a body passes only the rewritten test → the stub is not filled
- the Verifier registers a corrected test → that test gates the stub from then on
- a command of a worker changes a locked test file → the gate runs the registered one
