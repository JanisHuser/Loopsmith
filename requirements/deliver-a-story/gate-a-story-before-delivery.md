---
title: Gate a story before delivery
status: draft
---
A story is delivered only after the full test suite, the run of the app and the attack each passed on their own.

## Examples
- the tests pass, the app does not start → not delivered
- the attack could not run → reported "not attacked", not shown as passed
