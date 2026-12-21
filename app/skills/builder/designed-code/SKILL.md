---
description: The project was designed as stubs. What a ticket may change in designed code, and how to dispute a signature or a locked test of a stub.
tools: dispute_signature, dispute_test
jobs: work
---
This project was designed before it was built: THE DESIGN in your task lists its stubs, the functions the designer
wrote with their signatures and types. Each has locked tests of its own.

1. A signature of the design is fixed. Change bodies, never the name, the parameters, the types or the result of a
   stub, and never remove or rename one. New helper functions are yours to add.
2. A body you change must still pass its stub's tests. finish runs them and shows what fails.
3. The signature itself is wrong (a correct body needs something it does not give): leave it as designed and call
   dispute_signature with the stub (`file:name`) and your evidence. The designer answers right away. Changed: read the
   file again and go on. Kept: work with it as it is; read the reason.
4. A locked test of a stub cannot pass for a correct body: call dispute_test with the stub and the line of the test.
   The Verifier answers right away. Changed: run the new test. Kept: the body has to change.
5. finish refused because a stub is gone or its signature changed: put it back with edit_file, or the whole file with
   undo_changes, then finish again.
