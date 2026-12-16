---
description: A command of the plan is wrong: setup fails on a package that does not exist, or start, ready, smoke or test do not fit the app (wrong port, module or URL).
tools: set_run_commands
jobs: work
---
The plan's commands were the Architect's guess before the code existed. Correct them instead of bending the app to
them. `.loopsmith/plan.json` is only a copy: editing it changes nothing, set_run_commands changes the plan.

1. Read run_app's output: which step failed, setup, start, ready or smoke? Read the app's log and entry point.
2. setup failed: correct `setup`. A package that cannot be found does not exist under that name: use its real name, or
   leave it out when it is part of the language (nothing of Python's standard library is installed with pip).
3. start failed: if the app itself is broken, fix that: a missing package needs the skill `environment`, everything
   else is code. `start` runs the app; packages are never installed there. A port already in use is a process an
   earlier command left running: stop it with run_command.
4. If a command is wrong, call set_run_commands with the reason and only the commands to change. It tries them and
   runs run_app right away. A command cannot be removed or replaced by one that checks nothing.
