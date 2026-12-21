---
title: Wait for unfilled stubs
status: draft
---
A ticket starts only when every stub it calls is filled.

## Examples
- stub A calls unfilled stub B → A's ticket does not start
- stub B is filled → A's ticket starts
