---
title: Resolve a conflict without losing a side
status: draft
---
A conflict between two changes is resolved by an agent, and the result counts only when the tests pass.

## Examples
- both sides added a function to the same file → both are there
- the resolved file does not parse → not taken, asked again with the error
- no resolution passes → the merge is undone, the user is asked
