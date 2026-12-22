---
title: Keep sandboxes away from Loopsmith
status: draft
---
Code that runs in a sandbox cannot reach Loopsmith or control the sandboxes.

## Examples
- a command in a sandbox calls Loopsmith's address → no connection
- a command in a sandbox looks for the means to start containers → there are none
- a command in a sandbox downloads a package from the internet → works
