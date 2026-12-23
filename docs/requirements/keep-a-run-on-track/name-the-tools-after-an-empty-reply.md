---
title: Name the tools after an empty reply
status: draft
---
A run whose reply holds no text and no call of a tool is told which tools it has.

## Examples
- a run calls its skill as if it were a tool, and the model server drops the call → told that a skill is no tool, its tools named
- a run answers with text and calls no tool → reminded to go on with a tool, or to end with the one its skill names
