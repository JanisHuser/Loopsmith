---
title: Review the bodies of a requirement
status: draft
---
The Reviewer reads every body that serves a requirement before the requirement is done.

## Examples
- a body returns the values its tests expect without computing them → the Reviewer fails it, the stub is unfilled again
- every body does what its docstring says → the Reviewer passes
- a failed body → the finding is on the requirement and in the next call for that stub
