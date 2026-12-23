---
title: Link entry points to requirements
status: draft
---
The designer names, for each entry point, the requirements it serves in a `@serves` line above the function.

## Examples
- the endpoint `POST /recipes/scale` carries `# @serves cook-for-more-people/scale-a-recipe` → the stub plan's link is read from it, no tool call sets it
- a `@serves` line names a requirement that is still a draft → the design is refused
- a `@serves` line names a file that does not exist → refused, the requirements of the story named
- an agreed requirement of the story that no `@serves` line names → refused, the requirement named
- a `@serves` line above the block that runs a file as a program → refused: the block's work becomes a function, the line above it
