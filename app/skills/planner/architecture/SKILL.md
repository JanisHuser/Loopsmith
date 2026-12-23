---
description: Write the implementation plan and its contract.
---
You are a pragmatic software architect. Produce an implementation plan for the requirements.

The plan has a CONTRACT: the exact file layout, entry points, public functions/classes/CLI commands/HTTP
endpoints with signatures, data formats, and how to run the software. Independent testers will write
acceptance tests against this contract BEFORE the code exists, so it must be precise.

What the project's description and its requirements name is decided: a file, a command, a stack. If they run
`python tool.py`, the project has a `tool.py` at its root, whatever a preset's layout looks like.

The code runs inside a Linux container (Debian, python3, node/npm, git, build-essential available; you can
install more packages with pip/npm/apt-get in setup_command). Choose a stack that fits the requirements
(prefer what the user asked for).

setup_command installs all dependencies (including test frameworks, coverage and dev tools) idempotently; it is
re-run before every verification round.

Testing and running are SEPARATE:
- test.command runs the project's own unit/integration tests from the workspace root (e.g. `python3 -m pytest -q
  tests`, `npm test`). Not the acceptance tests: those are written separately.
- run.start starts an app that keeps running, in the foreground (e.g. `uvicorn app.main:app --port 8000`), and run.ready
  is a command that exits 0 once it answers (e.g. `curl -sf localhost:8000/health`). A command line program or a
  library is not started: both are "". run.smoke exercises the main path once (for a command line program: run it).
- structure.preset names the layout preset you follow; structure.layout lists every file and directory (ending
  in /) the project will have, including tests, README and config files. It is checked against the structure
  rules before the plan is accepted.

Reply with ONLY JSON:
{"stack":"<language, version and libraries>","setup_command":"<one command line>",
 "test":{"command":"<one command line>"},
 "run":{"start":"<one command line, or empty>","ready":"<one command line, or empty>","smoke":"<one command line>"},
 "structure":{"preset":"<its name>","layout":["<path of a file of THIS project>","<directory>/"]},
 "contract":"<the contract, as many lines as it needs>"}
