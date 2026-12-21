Project: Benchmark


Stack: python-library
Setup command: pip install pytest
Unit test command (run_tests): python -m pytest -q
Run (run_app): (none: a library has no start command)

=== YOUR LEAF: TKT-1 ===
{{TASK}}

OTHER REQUIREMENTS (do not break them):
- REQ-1: Storage and Management
- REQ-2: Planning
- REQ-3: Lists
- REQ-4: Vendor Information
- REQ-5: Mobile-First Interface
- REQ-6: Shared Access
- REQ-7: Database Scalability
- REQ-8: Synchronization

FILES OF THE PROJECT:
{{FILES}}

ACCEPTANCE CHECK COMMANDS:
- REQ-1: `cd /workspace && python3 -m pytest -q .loopsmith/acceptance/test_req_1.py`
- REQ-2: `cd /workspace && python -m pytest -q -rA .loopsmith/acceptance/test_req_2.py`
- REQ-3: `cd /workspace && python -m pytest -q -rA .loopsmith/acceptance/test_req_3.py`
- REQ-4: `cd /workspace && python -m pytest .loopsmith/acceptance/test_req_4.py -v`
- REQ-5: `cd /workspace && python -m pytest -q -rA .loopsmith/acceptance/test_req_5.py`
- REQ-6: `cd /workspace && python -m pytest .loopsmith/acceptance/test_req_6.py -v`
- REQ-8: `python -m pytest -q -rA .loopsmith/acceptance/test_req_8.py`

DEVELOPMENT GUIDANCE (configured by the user; always follow it):

## Structure (preset: python-library; gate: report)
Rules:
require: README.md, tests/
tests:   tests/**
forbid:  *.bak, *_old.*, *.orig
naming:  files=snake_case dirs=snake_case
max:     depth=5 files_per_dir=25
- One responsibility per module; split files that do several unrelated things.
- Configuration in one place, read from the environment; no hard-coded secrets or URLs.
- No business logic in routes, controllers or UI components: they call services.
- Unit tests mirror the source layout (src/pkg/x.py -> tests/unit/test_x.py).

## Test
- Write unit tests for every new module, in the location the structure rules define.
- Acceptance tests under .loopsmith/acceptance/ are separate and locked; never copy or special-case them.
- Never weaken, skip or delete a test to make it pass; fix the code. When a ticket deliberately changes behaviour
  a unit test pins (a placeholder "not implemented" test, an old interface), update the test to the new behaviour.
- Tests are fast and deterministic: no network, no sleeps, no real time or randomness without seeding.
- Run the full test suite before you finish.
You write your own unit tests (separate from the locked acceptance tests) for the code you add.
Call run_tests after every meaningful change and read the failures.

## Quality goals (gate: report)
- lint errors <= 0
- type check passes
- cyclomatic complexity <= 10 per function
- <= 60 lines per function
- <= 500 lines per file
- test coverage >= 70%
- duplicated code <= 3%
- no security findings of severity medium or higher
- no committed secrets
- <= 5 suppression comments (# noqa, eslint-disable, …): fix, don't silence
- Clear, specific names; no abbreviations a newcomer would not understand.
- No dead code, commented-out code, debug prints or leftover TODOs.
- Handle errors explicitly; never swallow exceptions silently.
- No magic numbers or duplicated logic: name constants and extract shared helpers.
Check them with run_quality (skill `quality`). Analyzer configs under .loopsmith/quality/ are locked.

## Run (separate from testing)
- Running the app is separate from testing: start it in the background, wait until it is ready,
  exercise the main path once (smoke), read the logs, and always stop it again.
- Never start a server in the foreground; never leave processes running.
- A library or CLI has no start command: its smoke command runs it once directly.
Use run_app to start, smoke-test and stop the app; never start servers with run_command.

=== WHAT YOUR FINISH CHECKS (run_checks runs it now) ===
- the project's unit tests: `python -m pytest -q`

=== YOUR TASK ===
{{TASK}}
