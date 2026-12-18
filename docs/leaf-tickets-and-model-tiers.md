# Leaf tickets and model tiers (design, not built yet)

Goal: build with a small, fast model that fits the GPU, without the extra mistakes eating the speed-up. The strong
model plans and judges; the small one fills in leaves that are fully specified; a leaf the small model cannot do
goes up a tier instead of looping.

## Why (RecipeManager, Dec 2026)

- 59 h of model time for 62 tickets, 44 h of it building: 16,200 builder calls at ~9 s each, one slot of
  qwen3-coder-30b partly offloaded (12 GB VRAM): ~500 tok/s prompt, ~25 tok/s generation. 435 M prompt tokens for
  3.3 M generated: the workload is prompt reading.
- A build starts at ~5.6 k tokens and grows to 20–30 k (the whole file tree, contract and every requirement;
  `read_file` output is 116 M of the builder's 333 M prompt tokens).
- 191 ticket failures: 93 the reviewer failing a whole requirement, 28 ticket-review prose, 37 unit tests, 17 the
  app's run, 13 locked checks. REQ-1 alone (15 acceptance criteria spread over F1 and F6) failed in F2–F5.
- 45 runs over 100 calls were 57 % of build time: workers circling a refusal (61 % of finishes refused). The finish
  gate now lists its checks up front, labels regressions and sends a repeated regression to dispute
  (app/loop/finish_gate.py, Builder.contradiction); this design builds on that.

## 1. Criteria, not requirements, are what features and tickets deliver

- A criterion is `REQ-n.k`: the k-th entry of the requirement's `acceptance_criteria` (1-based, stable: editing
  the requirement keeps ids, project/requirements.py already keeps checks valid on edits).
- The Architect assigns criteria to features: `features[i].criteria = ["REQ-1.1", "REQ-1.5", ...]`. A requirement
  may span features; `feature_plan.normalize` checks that every criterion is in exactly one feature and derives
  `features[i].requirements` (any of its criteria) for everything that still reads requirements.
- Acceptance tests are written per criterion: one test (subtest) per criterion, named with its id
  (`REQ-1.3: imports a recipe from a PDF`). The check command stays per requirement; the verifier writes a filter
  so the runner can select criteria (`node --test --test-name-pattern`, `pytest -k`), stored as
  `check.select = "... {criteria} ..."`. A check without select falls back to the whole requirement.
- Verification scope (ticket_qa.scope_for, verify.verify) becomes criteria: the criteria of features done so far
  plus the ones the ticket completes. A criterion of a later feature is never checked, reviewed or failed early:
  REQ-1's web import is F6's, so F2–F5 do not see it.
- The reviewer judges only the criteria in scope (its brief lists them; the others are named as "later, not now").
  Regression of criteria that passed: deterministic only (their check selection and the unit tests). The reviewer
  is asked again only when files of that criterion's tickets changed (verify.req_code already knows the files).

## 2. Leaf tickets: fully specified, small

The Scrum Master (role group `planning`) writes a tree as today (`parent`, only leaves are built), with hard limits
for leaves, enforced in `create_ticket` with an error that says how to split:

- `criteria`: 1–3 criterion ids it delivers (or none for a technical leaf, which then names the leaf it serves).
- `files`: the files it creates or changes (at most 3; tests count) and, per file, the functions or classes.
- `interface`: the signatures from the contract it implements or calls, copied in, so the worker need not read the
  contract or the callers.
- `done_when`: the unit test(s) that show it (path::name), written by the leaf itself or an earlier test leaf.
- Leaves of one parent are ordered by depends_on; a parent is done when its leaves are (as today).

The leaf's builder context (builder.context) is cut to what the leaf names: its files in full, the listed
interface, its criteria in full and one line per other requirement, no file tree beyond the leaf's directories, no
contract beyond its interface. Target: under 8 k tokens at the start of a run, so a 32 k context is enough.

`split_ticket` stays: a leaf the worker finds too big splits by the same limits.

## 3. QA: cheap per leaf, judged per parent

- Leaf done: the finish gate (deterministic: its done_when tests, the unit tests it owes, its criteria's check
  selection, no backup copies). No model review, no app run unless the leaf owes the run gate.
- Parent done (all leaves done): today's ticket QA on the parent: the checks of its criteria, the run gate, the
  ticket review against the parent's description, and the reviewer for criteria it completes. A finding goes to a
  new leaf under that parent (or reopens the leaf whose files it names), not to the whole parent.
- Feature QA rounds stay, scoped to criteria (section 1).

Expected effect: QA's model calls per ticket drop from every ticket to every parent; the flaky whole-requirement
reviews (93 failures) shrink to criteria that changed.

## 4. Model tiers with escalation

- New role group `leaf` (config.ROLE_KEYS: `leaf` -> `MODEL_LEAF`, workers.GROUPS gains `leaf`): builder runs on a
  leaf use it; `builder` stays the tier above. Empty `MODEL_LEAF`: leaves use the builder model (no change).
- Escalation by failures of the leaf (tickets.failures_counted): runs 1–2 on `leaf`, run 3 on `builder`, then the
  supervisor as today. A worker run on the higher tier says so in the ticket thread ("taken over by the builder
  model after 2 failed runs"), so QA and the Usage page can tell tiers apart.
- Contradictions (Builder.contradiction) and needs_user diagnoses do not escalate: a stronger model does not settle
  a requirement conflict; the verifier or the user does.
- Planning (Architect, Scrum Master) and judging (reviewer, QA, verifier, supervisor) on the strongest model
  available: a server with `roles=planning,review` (cloud via the anthropic provider, or the 30B), the builder and
  leaf groups on the local GPU.
- Routing gotcha seen in RecipeManager: a worker with `roles=ask,review` got 4 calls, most likely because the review
  role asked for the default model (MODEL_REVIEW unset), which only the first server serves. The Models page should warn when a role's model is
  served by no worker that takes its group.

Suggested setup for a 12 GB card: leaf = a 7–8 B coder fully on the GPU (32 k context, q8 KV cache); builder =
qwen3-coder-30b with `--n-cpu-moe`; planning/review = the strongest model reachable.

## 5. What changes where

| Area | Change |
|---|---|
| project/feature_plan.py | criteria on features, normalize/validate, scope by criteria |
| project/tickets.py | leaf fields (criteria, files, interface, done_when), limits, `tier(t)` |
| agents/scrum_master.py, skills/planner/plan-feature | leaf limits in create_ticket, tree first |
| agents/architect.py, skills/planner/architecture* | criteria per feature |
| loop/acceptance.py, skills/planner/acceptance-tests | one test per criterion, `check.select` |
| loop/ticket_qa.py, loop/verify.py | scope by criteria; leaf = finish gate only, parent = full QA |
| agents/builder.py | leaf context; model by tier |
| core/config.py, core/workers.py | `MODEL_LEAF`, group `leaf`, routing warning |
| tests/fakes/mock_llm.py | criteria in plans, a tree of leaves, one escalation |

Old projects: without `features[i].criteria` everything works by requirement as today (criteria derived as "all
criteria of the feature's requirements"); without leaf fields a ticket is checked as today.

## 6. How we know it works

On the next real project, from the Usage page and the tickets: builder calls per ticket, prompt tokens per call
(target: half), share of refused finishes (target: under 25 %), reviewer failures per criterion, time per feature.
Run RecipeManager's F6 again on the same hardware as a comparison.

## Open questions

- Who writes `done_when` tests: the leaf itself (TDD inside the run) or a separate test leaf before it? The second
  is cleaner for a small model, but doubles the leaves.
- Criteria ids when the user edits a requirement's list: renumber with a mapping, or give criteria stable ids
  from the start (`REQ-1.a`)?
- Is a 7–8 B model good enough for leaves at all? Measure with the mock-free loop on a small project before making
  it the default.
