---
title: Run a playbook before saving it
status: draft
---
A base or dev playbook is run in the sandbox when it is saved, and saved only when it runs through.

## Examples
- a playbook that installs a package the sandbox's sources lack → not saved, the error and close names shown, the one before kept
- a playbook that adds a package source and installs from it → saved, because it ran through
- a prod playbook → saved after its syntax check, and run in a fresh prod sandbox by its own check
- a machine without the tool that runs playbooks → saved, marked as not checked
