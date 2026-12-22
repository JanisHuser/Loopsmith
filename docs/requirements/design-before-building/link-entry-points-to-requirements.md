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
- the `@serves` line of a filled entry point is removed in a later design → the link is gone from the stub plan, the body stays
