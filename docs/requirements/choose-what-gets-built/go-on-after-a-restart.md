---
title: Go on after a restart
status: draft
---
A build that a restart cut off goes on by itself at the last step that was finished.

## Examples
- the machine restarts while a story is built → the build goes on without a click
- the same build is cut off three times within an hour → it waits for the user
- the owner switched this off → the build is shown as stopped, with a button to go on
