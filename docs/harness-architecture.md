# Harness architecture (proposal)

Status: proposal, nothing implemented. Part of the architecture change, see `contract-architecture.md`.

Replaces the earlier proposal in this file. What was built from it stays: providers, one base agent, skills as
`SKILL.md` files, budgets that never reset (`CLAUDE.md` describes them). Its Scrum Master sections are dropped:
tickets are no longer planned, they come from the stubs.

The harness is what turns a piece of work into model calls: who runs, on which model, what it may write, and what
happens when it fails.

## Runs

| Run | Model | Kind | May write |
|---|---|---|---|
| Requirements agent | big | chat | requirement and story files |
| System architect | big | one call | the systems and how they talk |
| Designer | big | tools | stubs: files, signatures, types |
| Verifier | big | tools | locked tests |
| Leaf builder | small | one call | one body |
| Reviewer | big | tools, read-only | nothing |
| DevOps, Exploiter | as today | tools | as today |

- A run may write only what its row says. `ToolBox` enforces it; a write outside is refused and names what the run
  can do instead.
- The model per run is a setting, not code.
- Whoever wrote something never judges it.

## One call

The leaf builder has no tools. Code builds the prompt, takes the answer and does the rest:

1. Prompt: the skill, the system's signatures, then the stub and its tests. The first two never change within a
   system, so the model server can reuse them.
2. Answer: the body, nothing else.
3. Code splices the body into the file and runs the gate.

## A stub's states

```
unfilled → filled        the gate passed
unfilled → blocked       it calls a stub that is not filled yet; it waits
unfilled → disputed      the builder says the signature is wrong; the designer decides
```

One table in code. Every change goes through it; a change that is not in the table is an error.

## When a stub fails

A fixed ladder, each step once, never reset:

1. one call, with the gate's output from the try before;
2. the same with the big model;
3. a run with tools;
4. a dispute to the designer;
5. the user.

A step counts as progress only if the gate's failures changed. No progress: the next step, not the same one again.

## Measured

Per stub, rolled up per story and project:

- stubs filled per minute (the headline);
- share filled at the first try;
- how far up the ladder each stub went;
- disputes, and how many changed a signature;
- tokens and time per stub.

A harness change is kept only if these get better against a baseline.

## Open

- Whether step 2 and step 3 are in the right order: the big model once, or the small model with tools.
- What the system architect writes, and where (the files for systems).
- Whether the Verifier needs the big model.
