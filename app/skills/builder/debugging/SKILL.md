---
description: The same test, check or error failed twice, or your fixes do not change the result.
jobs: work
---
Stop patching. Find the root cause first.

1. Reproduce the failure alone: one test with run_tests(target), or the failing command. Read the WHOLE output, and
   take the first error, not the last.
2. Write down in one line what you expected and what happened. Read the code on the path between the two, and the
   test or check itself: what exactly does it assert?
3. List two or three possible causes. Test the most likely one with a small probe (a print, a one-line script).
   Change code only once a probe has confirmed the cause.
4. When your earlier attempts were wrong, take them back instead of building on them.
Typical causes that look like a code bug and are not:
- Two test files expect different interfaces of the same code: keep the one that matches the contract, call
  allow_rewrite for the other with that reason, and delete it.
- A package is missing: load the skill `environment`.
- The locked check contradicts its requirement: load the skill `disputed-check`.
- The task is more than one run can do: load the skill `split-ticket`.
- The requirement can be read in two ways: call ask_clarification with your assumption.
5. Run the failing test again, then all of them.
