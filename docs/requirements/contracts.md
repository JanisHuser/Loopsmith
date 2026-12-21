# Contracts (proposal)

Status: proposal, nothing implemented. Part of the architecture change, see `README.md`.

What a contract is, who owns which part of it, and what was decided.

## Contracts

In the language of the project, not in a language of their own:

- strict types (pyright or mypy strict for Python, strict mode for TypeScript);
- tests written against the stubs by the Verifier, before the bodies exist;
- pre- and postconditions as cases in those tests, not as assertions in the body: the body is the builder's.

The signature belongs to the designer, the body to the builder. Code checks the boundary.

Decided:

- Python and TypeScript only at first: Loopsmith has to generate and read stubs reliably.
- Only for projects Loopsmith starts itself. Code that existed before has no contracts: a cloned or forked
  project keeps today's loop, with its Scrum Master, Ticket QA, Merger and Analyst. Two loops live side by side
  until existing code can be given stubs; what they share (sandboxes, gates, the attack, delivery) stays one.
- Not Rattle: a research preview from December 2026, unmaintained, and small models have never seen it. Proofs are
  harder to write than the code they prove.
- Not a Loopsmith runtime library: every built project would depend on it.
- Stories run one after another, in the order they were agreed. A stub that several stories reach is filled by
  the first of them. That is accepted, as long as the leaf builder gets faster.
- The designer does not design the whole project once: it runs again for each story that becomes agreed and adds
  to the stubs that exist.
- A body the leaf cannot write in one reply should have been two stubs: that is a rule for the designer.

Contracts show that code does what its signature promises. Whether the requirement is met, whether the app runs
and whether it can be attacked are still judged as today. The leaf builder sees its tests, so a passed gate does
not show that a body is honest: the Reviewer reads the bodies of a requirement before it is done.
