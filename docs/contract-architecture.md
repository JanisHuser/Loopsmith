# Contract architecture (proposal)

Status: proposal, nothing implemented.

## Problem

The Architect writes one prose contract and a flat task list for the whole project. The small model that builds a
ticket then has to design, find its way around the code and implement, all in one run. Tickets are split late, by
the builder, after it has already struggled.

## Idea

Design moves up to the big model. The small model only fills function bodies.

1. **System architect**: which systems exist, their stack and layers, and how they talk to each other. It writes
   one file per system, see `architecture-files.md`.
2. **Designer** (one run per system): writes the contract as real code: files, classes, signatures, types,
   docstrings, bodies left empty. The stubs must import and typecheck before any ticket exists.
3. **Tickets come from the stubs.** One ticket is one unfilled stub, ordered by the dependency graph. Code does
   this, no agent.
4. **Builder** fills one stub. `ToolBox` lets it write only that function or file.
5. **Gate per ticket**: typecheck plus the contract tests. No LLM judge.

A builder that cannot fill a stub because the signature is wrong disputes it. The dispute goes to the designer;
a changed signature reopens only the tickets that depend on it.

## Contracts

In the language of the project, not in a language of their own:

- strict types (pyright or mypy strict for Python, strict mode for TypeScript);
- pre- and postconditions as assertions;
- tests written against the stubs by the Verifier, before the bodies exist.

Loopsmith has to generate and read stubs reliably, so this starts with Python and TypeScript only.

Only for projects Loopsmith starts itself. Code that existed before is out of scope: it has no contracts.

Not Rattle: a research preview from December 2026, unmaintained, and small models have never seen it. Proofs are
harder to write than the code they prove. Not a Loopsmith runtime library either: every built project would depend
on it.

## Keeping contracts

The signature belongs to the designer, the body to the builder. Code checks the boundary.

- After every builder run, each stub's signature and types are compared with the stub plan. A change is undone and
  the builder is told to dispute it instead.
- Contract tests are locked like the acceptance tests: readable, not writable. Pre- and postconditions live there,
  not in the body.
- The strict typecheck runs over the whole project, so callers and callees agree.

An unfilled stub must not break other work:

- Stubs land on main before any feature starts, so every clone has every signature.
- A ticket starts only when the stubs it calls are filled. The dependency graph spans features.
- An unfilled stub raises its own error. A test that reaches one is "blocked on X", not a failure.
- A feature's gates (acceptance, Run, attack) start once every stub it reaches is filled.

Features therefore run mostly one after another. That is accepted, as long as the leaf builder gets faster.

## A faster leaf builder

The leaf stops being an agent. In order of expected gain:

1. **One call, no tool loop.** The prompt holds the stub, the signatures it calls and its tests. The model returns
   the body, code splices it in, the gate runs. On a failure: the gate's output and one more try, then a `ToolAgent`
   run, the bigger model or a dispute.
2. **Parallel leaves inside a feature.** Stubs that do not depend on each other are filled at the same time. Code
   inserts the bodies, so two leaves in one file do not conflict.
3. **A cheap gate per ticket.** Only that stub's tests and the typecheck. The full suite, Run and acceptance run
   once per feature.
4. **Tuning, each measured against a baseline:** more request slots on the model server, a fixed prompt prefix the
   server can cache, no thinking for small stubs.

A body the leaf cannot write in one reply should have been two stubs: that is a rule for the designer.

## Agents

| Agent | Change |
|---|---|
| Scrum Master (ticket planning) | removed: tickets are derived from the stubs |
| Ticket QA | removed for code tickets; stays for UI tickets |
| Supervisor | fallback only |
| Merger | fallback only (shared files such as route registries) |
| Builder | stays, loses `split-ticket` |
| Architect | becomes system architect and designer |
| Verifier, Reviewer, Exploiter, DevOps, PlanRepair | stay |
| Thinker, Realist, UI designer, Analyst, chats | unchanged |

Contracts show that code does what its signature promises. Whether the requirement is met, whether the app runs
and whether it can be attacked are still judged as today.

## Where it goes

- `project/`: the stub plan (what stubs exist, which depend on which, which are filled).
- `agents/`: the designer; the Architect narrowed to systems.
- `workspace/`: reading stubs from the code, the per-ticket gate.
- `loop/`: tickets from the stub plan; `ticket_qa`, `finish_gate`, `supervision` and `fixing` shrink.

## Open

- UI work and anything else whose "done" cannot be written as a test keeps an LLM judge. How much of a typical
  project is that?
- Measure before and after on the recipe manager (tickets per minute), starting with the designer and the derived
  tickets only.
