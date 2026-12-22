---
title: Say what an undo takes away
status: draft
---
An undo of a file the run itself edited says what it would take away before it does.

## Examples
- undo of a file in which the run changed 10 lines or more → not undone, the lines counted, the same call again undoes it
- undo of a file in which the run changed 3 lines → undone at once
- undo of a file the run never wrote → undone at once
