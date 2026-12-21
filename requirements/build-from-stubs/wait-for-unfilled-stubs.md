---
title: Wait for unfilled stubs
status: draft
---
A ticket starts only when every stub it calls is filled, and a test that reaches an unfilled stub counts as blocked.

## Examples
- stub A calls unfilled stub B → A's ticket does not start
- a test reaches unfilled stub B → reported "blocked on B", no failed try counted
