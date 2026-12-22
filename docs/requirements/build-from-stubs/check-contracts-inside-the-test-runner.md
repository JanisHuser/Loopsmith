---
title: Check contracts inside the test runner
status: draft
---
What a body calls and refuses is watched by a plugin of the project's test runner that Loopsmith brings to the sandbox.

## Examples
- the gate of a stub in a Python project → its tests run under pytest with Loopsmith's plugin, which reports what each function called and what left it
- the project's repository after a build → holds no file of the plugin, and its test command runs without it
- a project in a language that has no plugin yet → the gate runs as before, and the story's report says its contracts were not watched while running
- the plugin itself fails → the gate takes the result of the tests alone, and the failure is reported, not counted against the body
