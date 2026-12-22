# Verification report — calc

Iteration 0 · status **done**

| Req | Title | Check | Review | Result |
|---|---|---|---|---|
| REQ-1 | Add two numbers | pass | pass | ✅ |
| REQ-2 | Subtract two numbers | pass | pass | ✅ |
| REQ-3 | Reject invalid input | pass | pass | ✅ |
| REQ-4 | README documents usage | — | pass | ✅ |

## Features

- ✅ F0 Architecture: calc.py CLI entry point
- ✅ F1 Add and subtract (US-1)
- ✅ F2 Input validation [after F1] (US-2)
- ✅ F3 Documentation (US-3)

## Gates

| Gate | Result | Detail |
|---|---|---|
| tests | skipped | no test command in the plan |
| run | ✅ pass | smoke passed |
| structure | ✅ pass | gate report · 0 new / 0 violations |
| quality | ❌ fail | gate report · 0 new / 0 findings |

### Quality goals

| Goal | Target | Actual | |
|---|---|---|---|
| Lint + format errors | <= 0 | 0 | ✅  |
| Type errors | 0 | 0 | ✅  |
| Functions over complexity | 0 (max 10) | 0 | ✅  |
| Functions too long | 0 (max 60 lines) | 0 | ✅  |
| Files too long | 0 (max 500 lines) | 0 | ✅  |
| Test coverage | >= 70% | — | ❌ no unit tests exist yet |
| Duplicated code | <= 3% | — | skipped  |
| Security findings (medium+) | 0 | 0 | ✅  |
| Committed secrets | 0 | 0 | skipped  |
| Suppression comments | <= 5 | 0 | ✅  |

## Exploits

- attack on F3: unavailable (sandboxes are off: the app is only attacked in an isolated one)
- attack on F1: unavailable (sandboxes are off: the app is only attacked in an isolated one)
- attack on F2: unavailable (sandboxes are off: the app is only attacked in an isolated one)
- attack on main: unavailable (sandboxes are off: the app is only attacked in an isolated one)

## History

- TKT-1 QA (iteration 0): no requirement in scope · gates: run ✅ structure ✅ quality ❌
- F0 r1 (iteration 0): no requirement in scope · gates: run ✅ structure ✅ quality ❌
- TKT-3 QA (iteration 0): passing REQ-4 · gates: run ✅ structure ✅ quality ❌
- F3 r1 (iteration 0): passing REQ-4 · gates: run ✅ structure ✅ quality ❌
- TKT-2 QA (iteration 0): passing REQ-1, REQ-2, REQ-4 · gates: run ✅ structure ✅ quality ❌
- F1 r1 (iteration 0): passing REQ-1, REQ-2, REQ-4 · gates: run ✅ structure ✅ quality ❌
- TKT-4 QA (iteration 0): passing REQ-1, REQ-2, REQ-3, REQ-4 · gates: run ✅ structure ✅ quality ❌
- F2 r1 (iteration 0): passing REQ-1, REQ-2, REQ-3, REQ-4 · gates: run ✅ structure ✅ quality ❌
- it 0 (iteration 0): passing REQ-1, REQ-2, REQ-3, REQ-4 · gates: run ✅ structure ✅ quality ❌

## Token usage

82 LLM calls · 148'082 prompt + 10'746 completion tokens · 0.6 min · est. cost 0.0 CHF

