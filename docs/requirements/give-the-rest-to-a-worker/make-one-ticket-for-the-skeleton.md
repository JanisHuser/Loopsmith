---
title: Make one ticket for the skeleton
status: draft
---
A new project gets one ticket for its skeleton before the first story is designed.

## Examples
- a new project is built → its first ticket sets up the packages, the commands and one passing test, and no function of a story
- the worker of the skeleton writes a function with a body that computes → refused at the write: a signature and an empty body, the stories write the rest; the refusal shows the function with its body taken out
- the worker of the skeleton writes a function of one line that computes → refused the same way: only a body that passes on to another function stays
- the worker of the skeleton writes a test that calls a function → refused at the write: its one test imports the modules
- the worker of the skeleton writes a file of the plan's layout into another folder → refused at the write, the planned path named
- the worker writes its test beside the folder the test command runs → the failing test run says where the tests belong
- a gate of the skeleton's story fails and a ticket is made for it → that ticket's worker is refused the same writes
- a cloned project is built → that ticket only checks that its setup, its tests and its start work
