---
title: Fill independent stubs side by side
status: draft
---
Stubs that do not call each other are filled at the same time.

## Examples
- two unfilled stubs, neither calls the other → both calls run at the same time
- both stubs are in one file → the file holds both bodies, neither is lost
