---
title: Write a file, never a folder
status: draft
---
A run that tries to make a folder by writing a file is refused and told that a folder comes with its first file.

## Examples
- a run writes to the path of a folder that exists → refused: the path of a file inside it is asked for
- a run writes an empty file named like a folder that is missing → refused, nothing is written
- a run writes an empty file whose name has an ending → written
