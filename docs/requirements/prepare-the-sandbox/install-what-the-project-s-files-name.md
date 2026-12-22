---
title: Install what the project's files name
status: draft
---
Every sandbox installs the packages the project's own files list before a command needs them.

## Examples
- a worker adds a package to the project's list → the next test run finds it
- the list did not change → nothing is installed again
