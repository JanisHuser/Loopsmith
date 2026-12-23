---
title: Limit what the designer writes
status: draft
---
A designer run writes stubs and nothing else.

## Examples
- the run gives a stub a body → the body is taken out again when the run wants to finish, and the run is told
- the run writes the code into a function of the skeleton that did nothing yet → taken out the same way
- the run adds a function of one line that computes the result itself → taken out: a body of the designer only passes on
- the run adds an entry point that calls a stub and returns what it gives → accepted
- the run writes a requirement file or a test → refused, the stubs named as what it may write
