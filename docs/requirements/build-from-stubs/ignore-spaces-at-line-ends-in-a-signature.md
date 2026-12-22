---
title: Ignore spaces at line ends in a signature
status: draft
---
A stub's signature counts as changed only when what it says changed.

## Examples
- a merge leaves a space at the end of a docstring line → the design is kept, the finish is not refused for it
- a parameter is added to the signature → the design is broken, the dispute of a signature named
- the indentation of a docstring line changes → the signature counts as changed
