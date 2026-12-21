---
title: Refuse a malformed system file
status: draft
---
A save of a system file that breaks the format is refused and says what to fix.

## Examples
- a file without `Stack` → refused: "one line of stack"
- `Talks to` names a system that has no file → refused, the name shown
- an extra section "Classes" → refused
- a header field other than title and status → refused, the field named
- a title that differs from the file name → refused, both names shown
