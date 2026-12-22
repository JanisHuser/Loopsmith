---
title: Check contracts inside the test runner
status: draft
---
What a body calls and refuses is watched by a plugin of the project's test runner that Loopsmith brings to the sandbox.

## Examples
- the gate of a stub in a Python project → its tests run under pytest with Loopsmith's plugin, which reports what each function called and what left it
- the project's repository after a build → holds no file of the plugin, and its test command runs without it
- a stub with contract lines whose tests no plugin can run under (another runner, another language) → the gate takes the tests alone, and the log says its contracts were not watched
- the plugin itself fails or cannot be loaded → the tests run again without it, the gate takes their result alone, and the log says so
- the test command sets its own `PYTHONPATH` → the plugin is still loaded
