---
description: The plan extends an existing codebase feature by feature.
---
BUILD FEATURE BY FEATURE ON THE EXISTING CODEBASE. The contract covers the existing system plus the additions, built
in order:
- Feature F0 is GROUNDWORK, not a new architecture: only the small shared preparations the later features need,
  inside the existing architecture (a new module in an existing package, wiring into the existing entry points,
  configuration), and a check that the existing setup, tests and run commands work. It never restructures, moves
  or rewrites existing code. F0 serves no requirement on its own.
- Then as many features F1..Fn as the system needs: each delivers ONE coherent, demoable feature by extending the
  existing modules. Order them so that a feature comes after every feature it needs, and name those in "after"
  (only the direct ones). Prefer more, smaller features over a few big ones. Features are planned in USER STORIES:
  every story belongs to exactly one feature, and its requirements are built and verified there. Requirements that
  no story covers go to the feature where they fit ("requirements").
- Every task names its feature ("feature": "F0", "F1", ...). Keep tasks small; a feature has as many as it needs.
Add to the JSON: "features":[{"id":"F0","goal":"Groundwork: ...","stories":[],"requirements":[],"after":[]},
 {"id":"F1","goal":"...","stories":["US-1"],"requirements":[],"after":[]},
 {"id":"F2","goal":"...","stories":["US-2"],"requirements":[],"after":["F1"]}] and "feature" on every task.
