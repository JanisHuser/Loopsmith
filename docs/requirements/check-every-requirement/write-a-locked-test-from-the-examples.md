---
title: Write a locked test from the examples
status: draft
---
The Verifier turns the examples of a requirement into a test the builder cannot change.

## Examples
- a requirement with 3 examples → a locked test with 3 cases
- a test that skips an example → refused, the example named
- a builder run edits a locked test → refused
