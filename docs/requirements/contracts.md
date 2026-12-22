# Contracts (proposal)

Status: proposal. What exists in code is listed in `README.md`.

What a contract is, who owns which part of it, and what was decided.

## Contracts

In the language of the project, not in a language of their own:

- strict types (pyright or mypy strict for Python, strict mode for TypeScript);
- tests written against the stubs by the Verifier, before the bodies exist;
- pre- and postconditions as cases in those tests, not as assertions in the body: the body is the builder's.

The signature belongs to the designer, the body to the builder. Code checks the boundary.

What a signature cannot say stands in comment lines directly above the function, where code reads it. A comment
needs no import and no file of the project, and one parser reads it in every language:

```python
# @serves manage-recipes/create-a-recipe
# @calls RecipeService.create_recipe
# @refuses 400 when the name is empty, the servings are below 1 or a quantity is not above 0
@router.post("/", status_code=201)
async def create_recipe(recipe: Recipe) -> Recipe:
    """Store the recipe and return it with its new id."""
    raise NotImplementedError
```

```typescript
// @calls toGrams
// @refuses RangeError when servings is below 1
export function scale(recipe: Recipe, servings: number): Recipe {
```

| Line | States | Read by |
|---|---|---|
| `@serves` | the requirements an entry point serves | the stub plan's links, the design gate |
| `@calls` | the project's functions the body will call | the order stubs are filled in |
| `@refuses` | a case it refuses: what the caller gets, and when | the Verifier, and the check of its tests |

Reading the lines is the same in every language. Holding a body to them needs the language: while the tests of a
stub run, a plugin of the test runner watches what the body calls and what leaves it as an exception, and the gate
fails on a call no `@calls` line names and on a refusal no `@refuses` line states. Python first (pytest); the plugin
lives in the sandbox, never in the project.

The docstring keeps what the body does and what it returns. The contract lines belong to the signature: a builder
that changes one is undone. The rules are requirements, in `design-before-building/`,
`build-from-stubs/keep-the-contract-lines-of-a-stub.md` and
`check-every-requirement/test-a-refusal-only-as-the-contract-states-it.md`.

Decided:

- Python and TypeScript only at first: Loopsmith has to generate and read stubs reliably.
- Only for projects Loopsmith starts itself. Code that existed before has no contracts: a cloned or forked
  project keeps today's loop, with its Scrum Master, Ticket QA, Merger and Analyst. Two loops live side by side
  until existing code can be given stubs; what they share (sandboxes, gates, the attack, delivery) stays one.
- Not Rattle: a research preview from December 2026, unmaintained, and small models have never seen it. Proofs are
  harder to write than the code they prove.
- Not a Loopsmith runtime library: every built project would depend on it.
- Comment lines, not decorators: a decorator needs a module in every built project and exists in Python only. A
  comment costs the project nothing, and what it says is not there while the project runs; nothing needs it then.
- Comment lines, not a `Calls:` line and prose in the docstring: code can read and compare a tagged line, a
  sentence it cannot. The first run of RecipeManager2 (22 Dec) had a test that expected a status no stub stated.
- The parser reads the lines in any language. Finding the functions and their empty bodies is still Python only.
- Stories run one after another, in the order they were agreed. A stub that several stories reach is filled by
  the first of them. That is accepted, as long as the leaf builder gets faster.
- The designer does not design the whole project once: it runs again for each story that becomes agreed and adds
  to the stubs that exist.
- A body the leaf cannot write in one reply should have been two stubs: that is a rule for the designer.

Contracts show that code does what its signature promises. Whether the requirement is met, whether the app runs
and whether it can be attacked are still judged as today. The leaf builder sees its tests, so a passed gate does
not show that a body is honest: the Reviewer reads the bodies of a requirement before it is done.
