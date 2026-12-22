---
title: Take a stub test only when it fails at the stub
status: draft
---
The locked test of a stub is registered only when each of its failing cases stops at an empty stub.

## Examples
- a case builds a value a class of the project refuses, and fails before the stub is called → not registered, the case named with its error
- a case fails because the stub raises NotImplementedError → registered
- a case reaches another stub that is still empty → registered, the stub waits for that one
- a test taken before this rule has such a case → it is dropped at the next look, written again, the stub's ladder starts over
- the test is no pytest run, so its cases cannot be told apart → registered as before
