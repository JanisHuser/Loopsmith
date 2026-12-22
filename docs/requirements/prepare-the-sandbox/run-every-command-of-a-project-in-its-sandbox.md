---
title: Run every command of a project in its sandbox
status: draft
---
Commands of agents, checks and the app itself run in a sandbox that sees only the code they work on.

## Examples
- a story's worker runs a command → it sees the files of that story's copy and of nothing else
- a chat runs a command → it sees the main copy
- a command deletes everything it can reach → other projects and the locked tests are untouched
