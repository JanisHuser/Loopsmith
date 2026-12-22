---
title: Test a refusal only as the contract states it
status: draft
---
A locked test of a stub is taken only when the refusals it expects are the ones the stub's `@refuses` lines state.

## Examples
- the test asserts status 400 and the stub has no `@refuses 400` line → the test is refused, the status named
- the stub states `# @refuses ValueError when servings is below 1` and the test never expects `ValueError` → refused, the refusal named
- the test expects exactly the refusals stated → taken, when it also fails on the empty stub
- the test of a stub that calls another expects a refusal only the called stub states → taken: what a stub calls is part of what it promises
