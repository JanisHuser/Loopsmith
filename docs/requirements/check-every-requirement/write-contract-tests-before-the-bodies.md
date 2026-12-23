---
title: Write contract tests before the bodies
status: draft
---
The Verifier writes the tests of each stub before its body exists.

## Examples
- a designed system → every stub has a locked test before its ticket starts
- the Verifier of the stub `calc.py:main` → told the file its tests go into, a name the test runner collects
- the stub is the entry point of a requirement → its Verifier reads that requirement with the stub
- a stub without a test → its ticket does not start, the stub named
