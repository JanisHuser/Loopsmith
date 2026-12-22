---
title: Keep sandboxes away from Loopsmith
status: draft
---
Code that runs in a sandbox can control neither Loopsmith nor the sandboxes.

## Examples
- a command in a sandbox calls Loopsmith's address → refused, the access key is nowhere in the sandbox
- a command in a sandbox looks for the means to start containers → there are none
- a command in a sandbox downloads a package from the internet → works
