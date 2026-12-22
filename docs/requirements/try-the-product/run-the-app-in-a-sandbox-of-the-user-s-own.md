---
title: Run the app in a sandbox of the user's own
status: draft
---
The user's app runs in a sandbox apart from every agent.

## Examples
- the user starts the app during a build → both go on, neither sees the other's files
- the user starts it again → a new sandbox with the code of now, the old one is gone
- the user stops it → its sandbox is removed
