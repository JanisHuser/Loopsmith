# Contract architecture (proposal)

Status: proposal, nothing implemented.

## Problem

The Architect writes one prose contract and a flat task list for the whole project. The small model that builds a
ticket then has to design, find its way around the code and implement, all in one run. Tickets are split late, by
the builder, after it has already struggled.

## Idea

Design moves up to the big model. The small model only fills function bodies.

1. **System architect** (only when a project has more than one system): which systems exist and how they talk to
   each other.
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

Not Rattle: a research preview from December 2026, unmaintained, and small models have never seen it. Proofs are
harder to write than the code they prove. Not a Loopsmith runtime library either: every built project would depend
on it.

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
- Existing codebases: stubs are added inside the existing layout. Untyped code has no contract to check against.
- Measure before and after on the recipe manager (tickets per minute), starting with the designer and the derived
  tickets only.
