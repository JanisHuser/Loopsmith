# What the benchmarks showed (2026-12-21)

All runs on the office PC (RTX 4070 SUPER 12 GB, llama-server, one model on the GPU at a time), reasoning off,
seven cases. One file per run in this folder (`<label>.jsonl`, one trial per line, without the transcripts). An
accepted trial is one whose hidden check passes. Headline: accepted tasks per minute, and for the leaf builder
stubs filled per minute.

## 1. The 8B as a worker with tools (how Loopsmith used it)

| Run | Variant | Accepted | Accepted / minute |
|---|---|---|---|
| `8b-bare` | short brief, six tools, edits by exact old text | 6 of 21 (29 %) | 0.26 |
| `8b-loopsmith` | Loopsmith's prompt and its 18 tools | 7 of 21 (33 %) | 0.35 |
| `8b-lines` | edits by line number | 6 of 21 (29 %) | 0.29 |
| `8b-whole` | whole-file writes | 9 of 21 (43 %) | 0.21 |
| (log only, stopped) | edits by function name | 10 of 16 (62 %) | 0.52 |

Causes, read from the transcripts:

- **Code inside a tool call's JSON arrives damaged.** `r"[^a-z0-9]"` becomes `r"[^"]a-z0-9""`, `\n` is escaped
  twice. The same model writes the same line correctly as plain text. Most failed trials end with a file that no
  longer parses.
- **It repeats a failing call**, up to 19 times in a row, instead of reading the refusal.
- **Loopsmith's prompt and tools are not the cause**: the bare run is no better.

## 2. The leaf builder of the proposal: one call per stub, the body as the answer

The file, the stub's signature and docstring and its tests are given (the designer's and the Verifier's work, on the
big model). These rows measure the leaf's part only.

| Run | Variant | Accepted | Accepted / minute | Stubs filled | Stubs / minute |
|---|---|---|---|---|---|
| `8b-body` | 2 calls, retry "same" | 11 of 21 (52 %) | 10.7 | 20 of 30 | 19.5 |
| `8b-body-diagnose`, `-hot`, `t-base` | 2 calls, retry "diagnose" | 59 of 84 (70 %) | 11.7 to 14.4 | 95 of 120 | 19.8 to 22.4 |
| `t-plan` | + plan from the tests | 33 of 42 (79 %) | 8.9 | 51 of 60 | 13.8 |
| `t-fresh`, `t-fresh-plan` | failed body in a new conversation | 28, 31 of 42 | 13.8, 9.0 | 46, 49 of 60 | 22.6, 14.2 |
| `t-samples` | three bodies per retry | 32 of 42 (76 %) | 10.3 | 50 of 60 | 16.1 |
| `t-advice`, `t-plan-advice` | retry "advice", 2 calls | 31, 31 of 42 | 10.8, 10.2 | 49, 49 of 60 | 17.0, 16.1 |
| `t-plan-advice3`, `-hot` | plan, advice, 3 calls | 74 of 84 (88 %) | 11.4, 10.4 | 110 of 120 | 16.8, 15.6 |
| `u-advice-full` | + the gate's output in full | 37 of 42 (88 %) | 10.6 | 55 of 60 | 15.8 |
| `u-ladder`, `u-ladder-full` | retry "ladder", 3 calls | 33, 35 of 42 | 7.4, 9.0 | 51, 53 of 60 | 11.4, 13.6 |
| `u-ladder-full-rules` | + plan from the rules too | 37 of 42 (88 %) | 9.2 | 55 of 60 | 13.7 |
| `u-ladder-full-focus` | plan from the tests, + the stub at the end | 31 of 42 (74 %) | 7.7 | 49 of 60 | 12.2 |
| **`u-ladder-full-rules-focus`, `-b`** | **rules, stub at the end, full output, ladder, 3 calls** | **81 of 84 (96 %)** | **13.2, 11.4** | **117 of 120** | **19.0, 16.5** |
| `u-rules-focus-2calls` | the same with 2 calls | 31 of 42 (74 %) | 9.0 | 49 of 60 | 14.2 |
| `30b-body-plain` | the 30B, 2 calls, retry "same" | 21 of 21 (100 %) | 11.6 | 30 of 30, all at the first call | 16.6 |
| `30b-body-tuned` | the 30B, plan, advice, 3 calls | 21 of 21 (100 %) | 5.3 | 30 of 30 | 7.6 |

What it means:

- **The step from a worker with tools to one call per stub is the big one**: 0.3 accepted tasks a minute become
  more than 10, on the same model and the same tasks.
- **A plan before the code** (one line per rule of the docstring and per assertion) fixes most first-call misses.
- **The failed body must not be shown again.** Shown its own failed body, the 8B explains the fault correctly and
  sends the same body. One sentence of advice in a new call breaks that.
- **The third call matters**: the same variant with two calls stays at 74 %.
- **The gate's output must be whole**: pytest's default abbreviates both sides of a comparison (`'id,name,gram...20'`),
  and the missing part was the fault.
- 42 trials move by about three accepted either way between two runs of the same variant. The winner was run twice
  (41 and 40 of 42); single rows within three of each other are not different.
- **The 30B fills every stub at the first call**, at about the same stubs per minute as the tuned 8B, and needs no
  tuning (the plan only slows it down). With one model on the GPU at a time it would also save the model change.
  Which model fills stubs is a setting; it was not changed.

## Not measured

- Reasoning switched on for the 8B (the model server has it off for that model).
- The fenced edit variant after its parser was corrected.
- The 30B as a worker with tools on these tasks.
