---
description: The app works, but run_app uses a wrong start, ready or smoke command (wrong port, a URL the app does not serve).
tools: set_run_commands
jobs: work
---
The plan's run commands may be the Architect's guess. Correct them instead of bending the app to them.

1. Read run_app's output: which step failed, start, ready or smoke? Read the app's log and entry point.
2. If the app itself fails to start, fix that: a missing package needs the skill `environment`, everything else is
   code. A port already in use is a process an earlier command left running: stop it with run_command.
3. If the command is wrong, call set_run_commands with the reason and only the commands to change. It runs run_app
   right away. A command cannot be removed or replaced by one that checks nothing.
