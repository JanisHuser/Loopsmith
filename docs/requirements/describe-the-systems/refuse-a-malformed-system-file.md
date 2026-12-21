---
title: Refuse a malformed system file
status: draft
---
A save of a system file that breaks the format is refused and says what to fix.

## Examples
- a file without `Stack` → refused: "one line of stack"
- two packages that import each other on separate lines of `Layers` → refused, both named
- an extra section "Classes" → refused
- a header field other than title and status → refused, the field named
- a title that differs from the file name → refused, both names shown
