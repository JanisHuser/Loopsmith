---
title: Plan the stack and the commands once
status: draft
---
Before the first story of a new project is built, the Architect decides its stack, its files, its contract and its commands.

## Examples
- a build is started for the first time → one plan, then a skeleton that every story is built on
- the requirements run `python calc.py add 7 2` and the plan has no `calc.py` → the plan gets the file, at the path they name it by
- the plan would start `python calc.py` and try it with `python calc.py add 7 2` → a command line program: nothing to start
- the plan starts nothing and waits for an address to answer → nothing to wait for
- the plan tests with `pytest -q tests` → saved as `python3 -m pytest -q tests`: a test finds the project's own files
- the setup installs the project itself and the layout names no file that says how (`pyproject.toml`, `setup.py`) → saved without that install
- a story is agreed later → no new plan
