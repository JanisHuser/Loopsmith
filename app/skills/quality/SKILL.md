---
description: Check or fix lint, types, complexity, file length, duplication and the structure rules.
tools: run_quality
jobs: work
---
run_quality checks what the quality and structure gates check. Analyzer configs under `.loopsmith/quality/` are
locked.

- Fix findings at their root: split long functions, remove duplication, fix types, move files to where the structure
  rules want them (`git mv`, then fix the imports). Never add suppression comments.
- Formatting: run `ruff format <files>` or `npx prettier --write <files>` on the files you changed.
- Only touch findings in code your task changes, unless the findings are your task.
- Run run_tests afterwards: a quality fix must not change behaviour.
