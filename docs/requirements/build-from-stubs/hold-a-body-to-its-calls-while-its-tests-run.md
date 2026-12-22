---
title: Hold a body to its calls while its tests run
status: draft
---
A stub's gate fails when its body, while its tests run, calls a function of the project that its `@calls` lines do not name.

## Examples
- the body of `scale` calls `to_grams`, and `# @calls to_grams` stands above it → the gate passes
- the body calls `Recipe.total` and no `@calls` line names it → the gate fails, the call named, the builder told to drop it or dispute the signature
- the body calls `math.ceil` or a function of an installed package → not counted: only the project's own functions are
- a `@calls` line names a function the body never calls → the gate passes: the line says what a body may call
- a stub designed before this rule, without contract lines → its calls are not checked
