---
title: State the contract in comments
status: draft
---
The designer states what a stub serves, calls and refuses in comment lines directly above the function.

## Examples
- a stub that needs `to_grams` → the line `# @calls to_grams` stands above it, and its docstring has no `Calls:` line
- a design whose stub names what it calls in a `Calls:` line of the docstring → refused, the stub and `@calls` named
- a stub that calls nothing, serves nothing and refuses nothing → no contract line, the design is accepted
- a project with contract lines → it holds no file and no import for them, and runs the same with the lines removed
- a stub designed before this rule, with a `Calls:` line and no contract line → its calls are read from the docstring until its story is designed again
