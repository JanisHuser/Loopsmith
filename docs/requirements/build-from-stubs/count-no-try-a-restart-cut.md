---
title: Count no try a restart cut
status: draft
---
A try of a stub that a restart or a stop of the engine cut is made again at the same step.

## Examples
- the engine is shut down while the leaf model writes a body at step 2 → after the start the stub is tried at step 2
- the engine is restarted in the dispute step, before the designer was asked → the dispute step runs again, the stub does not wait for the user
- a dispute was open when the engine was killed → at the start it is closed and the stub can be filled
- a try ends with a body that fails its test → the next try is one step higher
