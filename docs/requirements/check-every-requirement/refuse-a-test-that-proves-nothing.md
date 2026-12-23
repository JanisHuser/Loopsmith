---
title: Refuse a test that proves nothing
status: draft
---
A locked test of a stub is taken only when it fails while the stub is empty.

## Examples
- a test that passes while the body only raises NotImplementedError → refused, never locked
- a test that expects NotImplementedError from a stub whose signature does not name it → refused, the reason named
- a test of a stub that starts the whole program and never calls the stub → refused: the test calls the function with values
