---
title: Register a check before finishing
status: draft
---
A Verifier's run ends only with a check it registered.

## Examples
- the Verifier of a requirement file calls finish with no check registered → refused: what a test of missing code looks like
- the Verifier runs its test before the code exists, and it fails → told that this is right, and to register the test as it is
- a registration was refused, then finish → refused, with what the registration was refused for
- a run ends on its third refused finish → the check is asked for again where checks are next ensured
- three runs without a check → the requirement is left to the review, with a warning
