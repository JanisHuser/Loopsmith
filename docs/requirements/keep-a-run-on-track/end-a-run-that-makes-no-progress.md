---
title: End a run that makes no progress
status: draft
---
A run ends when it repeats itself without changing anything.

## Examples
- the same refused call for the third time in a row → told what else it can do
- it writes a file with the content the file has → told that this file is done, and to go on with the rest of its task
- fifteen steps without a changed file or a new test result → the run ends as failed, with what it found
- it reads its files again after its memory was shortened → not counted as standing still
