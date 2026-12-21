---
title: Count a blocked test as blocked
status: draft
---
A test that reaches an unfilled stub counts as blocked, not as failed.

## Examples
- a test reaches unfilled stub B → reported "blocked on B", no failed try counted
- a test fails inside the stub's own body → a failed try
