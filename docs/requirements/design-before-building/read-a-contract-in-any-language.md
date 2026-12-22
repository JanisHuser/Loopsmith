---
title: Read a contract in any language
status: draft
---
One parser reads the contract lines of a function, whatever language its file is written in.

## Examples
- `# @calls to_grams` above a Python function and `// @calls toGrams` above a TypeScript function → both read as what the function calls
- contract lines above the decorators of a function (`@router.post("/")`) → read as that function's
- a blank line between a contract line and the function → the line belongs to no function: the design is refused, the line named
- a comment line with a tag the parser does not know (`# @returns a recipe`) → refused, `@serves`, `@calls` and `@refuses` named
- a comment above a function without any tag → an ordinary comment, no part of the contract
