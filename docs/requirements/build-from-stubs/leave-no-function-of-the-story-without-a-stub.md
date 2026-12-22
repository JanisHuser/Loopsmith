---
title: Leave no function of the story without a stub
status: draft
---
A design is accepted only when every function the skeleton left for its story is reached from an entry point.

## Examples
- an endpoint is a stub and the service function it passes on to still says "not implemented yet (F1)" → the designer's finish is refused, the `Calls:` line named
- the endpoint's docstring names the service function in its `Calls:` line → both are stubs, the service function is filled first
- a function that says "not implemented yet (F2)" while F1 is designed → it stays as it is
- a story designed before this rule with such a function left → it is designed once more, its unfilled stubs start their ladder again
- the second design leaves the function out as well → the story is not designed a third time
