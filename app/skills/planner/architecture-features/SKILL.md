---
description: The plan is built feature by feature.
---
BUILD FEATURE BY FEATURE. The contract still covers the COMPLETE system, but it is built in order:
- Feature F0 is the ARCHITECTURE: the walking skeleton of the whole system: the full file layout, entry points,
  every public module/class/function/CLI command/endpoint from the contract with its real signature, the wiring
  between components, setup, the unit test harness with a first passing test, and working run commands.
  F0 serves no requirement on its own.
- Then as many features F1..Fn as the system needs: each delivers ONE coherent, demoable feature. Order them so
  that a feature comes after every feature it needs, and name those in "after" (only the direct ones). Prefer
  more, smaller features over a few big ones. Features are planned in USER STORIES: every story belongs to exactly
  one feature, and its requirements are built and verified there. Requirements that no story covers go to the
  feature where they fit ("requirements").
- A requirement is built in one feature, but some of its criteria may need a later feature's work (REQ-1's "imports
  a recipe from a web page" needs the importer F6 builds). List those criterion ids in that later feature's
  "criteria": ["REQ-1.9"]. They are built and checked there, and not held against the features before it. Use it
  only for criteria that cannot work before that feature.
- Every task names its feature ("feature": "F0", "F1", ...). Keep tasks small; a feature has as many as it needs.
Add to the JSON: "features":[{"id":"F0","goal":"Architecture: ...","stories":[],"requirements":[],"after":[]},
 {"id":"F1","goal":"...","stories":["US-1"],"requirements":[],"after":[]},
 {"id":"F2","goal":"...","stories":["US-2"],"requirements":[],"criteria":["REQ-1.9"],"after":["F1"]}] and "feature" on every task.
