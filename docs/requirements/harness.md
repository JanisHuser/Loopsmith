# Harness (proposal)

Status: proposal. What exists in code is listed in `README.md`.

How a piece of work becomes model calls, the states of a stub, and what is measured.

## Runs

The harness is what turns a piece of work into model calls: who runs, on which model, what it may write.

| Run | Model | Kind | May write |
|---|---|---|---|
| Requirements agent | big | chat | requirement and story files |
| System architect | big | chat | system files |
| Designer | big | tools | stubs: files, signatures, types |
| Verifier | big | tools | locked tests |
| Leaf builder | small | one call | one body |
| Reviewer | big | tools, read-only | nothing |
| DevOps, Exploiter | as today | tools | as today |

`ToolBox` enforces the last column. The model per run is a setting, not code.

Stories: `choose-the-model-for-each-run`, `check-every-requirement`.

## The leaf builder

The leaf stops being an agent: one call, no tools. Code builds the prompt, takes the answer and does the rest.

1. Prompt: the skill, the system's signatures, then the stub's tests and the stub. The first two never change
   within a system, so the model server can reuse them.
2. Answer: one line per rule of the docstring and per assertion of the tests, then the body in one fenced code
   block. Code reads the body from the last block; an answer that is no body is a failed try.
3. Code splices the body into the file and runs the gate. Code inserts the bodies, so two leaves in one file do not
   conflict.

Tuning, each measured against a baseline: more request slots on the model server, the fixed prompt prefix, no
thinking for small stubs. Measured on 2026-12-21 (`benchmarks/results/README.md`): the lines before the body, the
stub last in the prompt, the gate's output with whole comparisons, and a retry that asks for the reason first took the
small model from 70 % to 96 % of the tasks.

## A stub's states

```
unfilled → filled        the gate passed
unfilled → blocked       it calls a stub that is not filled yet; it waits
blocked  → unfilled      every stub it calls is filled
unfilled → disputed      the builder says the signature or a test is wrong
disputed → unfilled      the designer (signature) or the Verifier (test) decided: changed, or kept with a reason
filled   → unfilled      its signature, one it calls or its test changed; its gate fails later; the Reviewer
                         rejects its body
```

One table in code (`app/project/stub_plan.py`). An empty stub cannot show what it will call: the designer names
it in a contract line above the function (`# @calls to_grams`), and code writes every empty body so that it names its
stub.
That is how a test that reaches an empty stub is told from a failed one. What a failing stub goes through is the ladder in `stop-repeating-a-failure/`; its six steps
are stated there and nowhere else.

## Measuring

Stubs filled per minute is the headline between two harness changes. It rises when stubs get smaller, and today's
loop has no stubs: against today's loop, and whenever the designer changes, the headline is requirements done per
hour, with the tokens per requirement. A harness change is kept only if the numbers get better against a baseline.
The time of a story is shown per kind of run, so that design and test writing are not hidden behind a fast
leaf. First measurement: the recipe manager, with the designer and the derived tickets only.

Story: `see-whether-a-change-helped`.
