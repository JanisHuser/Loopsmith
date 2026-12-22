# Leaves side by side (built; the office settings below turn it on)

Today a feature builds its tickets one at a time: a worker builds a leaf, QA checks it, then the next leaf starts.
Features run side by side only when they do not build on each other, and in RecipeManager every feature builds on F0.
This design lets the specified leaves of one feature run at the same time, each in a clone of its own, on as many model
slots as there are: two on the GPU's small model and one on the Mac when it is on.

## Where the time goes (RecipeManager F0, office PC, 18 Dec)

| | |
|---|---|
| leaf runs | 90–260 s each, 85–90 % of it waiting for the model (17–38 calls per run) |
| between two leaves | 17–27 s (QA's gates, git), 60–450 s when an LLM QA or DevOps ran in between |
| F0 so far | 2192 s from the first worker to the last, 1469 s of it in worker runs |
| GPU, qwen3-8b | 83 tok/s generating, one call at a time today; the 30b: 30 tok/s |
| Mac, qwen3:8b (Ollama) | 15 tok/s generating, 160 tok/s reading the prompt: about a fifth of the GPU's 8b |

A leaf is bound by the model, not by its tests. Running two leaves side by side gains only what the model servers can
serve at once: a second slot on the GPU (two calls batched: about 1.6–1.8× the throughput of one) and the Mac (about
+20 % of one GPU slot). The other gain is the gaps: while one leaf's gates run, another leaf's calls use the GPU.

## The pieces

### 1. Which leaves may run together

A leaf may start beside the running ones when:

- its dependencies are DONE (merged into the feature branch), as today;
- its `files`, and the files of its `done_when` tests, share none with a running leaf;
- it names no **shared file**: dependency manifests and lock files (requirements*.txt, pyproject.toml, package.json,
  package-lock.json, …), migrations, `__init__.py`, the app's entry point. A leaf that does runs alone: nothing else
  starts beside it and it starts only when nothing else runs;
- fewer than `LEAF_PARALLEL` leaves of the project run (a new setting; 1 = today's behaviour).

Old-style tickets (without `files`) run alone, as today.

`tickets.take(...)` becomes `tickets.take_many(p, sid, running, n)`: up to `n` ready leaves, in today's order (priority
A, bugs, creation order), that may run beside `running` and each other. The feature lock ("a ticket waits for QA,
nothing else starts") becomes per leaf.

### 2. A clone per running leaf

The feature clone is to its leaves what main is to its features (workspace/clones.py), one level down:

```
projects/<pid>/features/<sid>/workspace               the feature's clone, on the feature branch: the leaves' hub
projects/<pid>/features/<sid>/leaves/<tid>/workspace  a leaf's clone, on leaf/<tid> off the feature branch's head
```

- `leafclones.ensure(pid, sid, tid)` clones the feature branch's head. A leaf that failed keeps its clone and is refreshed
  (the feature branch merged into it) before its next run, as `clones.refresh` does for features.
- Each leaf clone gets a sandbox of its own (workspace/sandbox.py: one per workspace). It starts from the feature's
  provisioned image, so no playbook runs again. `SANDBOX_MAX` caps the sandboxes in use, as today.
- The locked acceptance checks are synced into the leaf clone before its finish gate and its QA, from the same
  authoritative copy (`clones.sync_checks`).
- `store.in_leaf(pid, sid, tid)`: inside it, `store.workspace(pid)` is the leaf's clone (as `in_feature` is the
  feature's).

### 3. A leaf's life

1. **Take**: the leaf goes to ASSIGNED; its clone is made or refreshed.
2. **Build**: the worker runs in the leaf's clone, as today: bundle, done_when tests, finish gate (it runs the leaf's
   tests and checks in the leaf's clone).
3. **QA**: gate-only for a leaf, as today, in the leaf's clone.
4. **Merge** (PASS), one at a time per feature (a merge lock per feature):
   - merge `leaf/<tid>` into the feature branch; files are disjoint, so git merges it cleanly;
   - run the leaf's done_when tests and the feature's own checks once more on the feature clone. Two leaves that
     passed alone can break together (one changed a function the other calls);
   - green: DONE, the leaf's clone is thrown away; its parent's review is due when all its siblings are DONE (as
     today);
   - git conflict, or red after the merge: the merge is undone, and the leaf goes back to READY with priority A. Its
     next run starts in its clone refreshed onto the new feature head, with the failing output in its thread. This costs
     it no attempt on its ladder: the failure is the merge's, not its own.
5. **FAIL** in its own gate or QA: as today (its ladder), its clone stays for the next run.

### 4. Who runs it: the queue, one level down

A feature's job no longer works its tickets itself. It plans (Scrum Master), writes its checks, then schedules its
leaves, the way `features.schedule` schedules features:

- `leaves.schedule(pid, sid)` launches a queue job per leaf that may start now (`runner.launch(..., lane=f"{sid}/{tid}")`).
  Leaf lanes of one feature do not clash in the work queue; each holds one queue worker while it runs.
- When a leaf job ends it calls `leaves.schedule` again. When no leaf of the feature is running and none can start, it
  launches the feature's round job: the reviews due (parent reviews, the 30b's turn), then the feature's verify round.
  Work the round sends back schedules leaves again; the rounds budget counts as today.
- No LLM work runs on a thread of its own: every leaf is a queue item (CLAUDE.md).
- `WORKERS` must be at least `LEAF_PARALLEL` + 1 (one stays free for chats). The Settings page says so next to
  `LEAF_PARALLEL`.

### 5. Model slots: a run stays on one server

Each leaf run is placed on a model server when it starts, and all its calls go there. That keeps Ollama's and
llama.cpp's prompt cache warm (a leaf's calls share their prefix), and it decides the run's model turn:

- **GPU, router mode**: the slots per model come from its preset's `--parallel` (read from `/models` as `--ctx-size` is
  read now). The 8b preset gets `parallel = 2` and `ctx-size = 65536`, 32k per slot (llama.cpp splits the context
  between slots); that is about 5 GB of weights and 4.8 GB of q8 cache, which fits next to nothing else in 12 GB (the
  30b is never loaded at the same time). The 30b keeps one slot.
  - The window of a model becomes ctx-size / parallel: what one call can use (workers.windows).
  - Slots become per model, not per server: `workers.try_acquire` counts the busy calls of the model on that server.
- **Mac**: a worker line `roles=leaf,ask,review model=qwen3:8b-ctx32k slots=1`. A run placed on the Mac does not take
  part in the GPU's model turns (core/swap.py): its calls never reach the GPU.
- **Placement order**: a free GPU slot of the loaded model first, then the Mac. The Mac (a fifth of the speed) gets
  only a leaf that no other ready leaf depends on, so a slow run never holds the feature back.
- **The Mac goes away mid-run** (it sleeps, the lid closes): its call fails as unreachable, the worker is skipped for
  COOLDOWN seconds (workers.mark_down), and the run moves to the GPU for its next call (it waits for the leaf model's
  turn). The run's messages are Loopsmith's, so nothing is lost but the Mac's prompt cache.
- An escalated leaf (the ladder's builder step) runs on the 30b and waits for its turn, as today; it holds its queue
  worker while it waits, and the GPU's small-model slots stay with the other leaves until the turn passes.

### 6. What the user sees

- The Lanes page shows a feature's lane as today; the tickets in it show each running leaf as in progress (several at
  once) with its own current step in the ticket side panel. The lane's own step reads "3 leaves running: TKT-7,
  TKT-8, TKT-9". This needs a check of lanes.js and lanepanel.js with several leaves IN PROGRESS: the data has them
  already (a route may add keys, never drop one: tests/unit/api/test_contract.py).
- The Sandboxes page lists the leaf sandboxes under their feature.
- The Models page shows each server's busy slots per model.

## Settings

| key | default | |
|---|---|---|
| `LEAF_PARALLEL` | 1 | leaves of the project at once; 1 = one at a time (today) |
| `WORKERS` | 3 | must be ≥ LEAF_PARALLEL + 1 |
| `SANDBOX_MAX` | 4 | each running leaf holds one sandbox |
| `LEAF_SHARED_FILES` | the list in §1 | files a leaf that names them must not share with a running leaf |

For the office PC: `LEAF_PARALLEL = 3`, `WORKERS = 4`, 8b preset `parallel = 2`, `ctx-size = 65536`, and the Mac line
with `roles=leaf,ask,review`.

## What can go wrong

- **Coupled leaves that touch different files** (one calls what the other writes): their dependency should say so
  (the Scrum Master's job). The test after the merge catches what it misses, and the leaf is rebuilt on the new head.
- **Many leaves, little VRAM**: two slots on the 8b leave each call 32k. Leaf bundles are about 8k, so runs compact
  earlier but fit. The 30b is unaffected.
- **Disk and memory**: a clone and a sandbox per running leaf. RecipeManager's repo is small; SANDBOX_MAX caps the
  containers.
- **A restart mid-leaf**: the leaf clones persist; `requeue_orphans` puts ASSIGNED leaves back to READY, and their
  clones continue (step 7 of the redesign).

## Build order

1. **Built.** Slots per model on one server, and runs placed on one server (core/workers.py, llm.py, swap.py). On its
   own it lets the Mac take leaves. `workers.placed()` places a run (runtime.loop does it for every run), the loop
   keeps a run off the Mac with `with workers.only_default(): agent.run()`. The per-model slots are read with
   CONTEXT_FROM_SERVER on, as the windows are.
2. `take_many` with the file rules and the per-leaf lock (project/tickets.py, domain/leaves.py). **Built.**
3. Leaf clones and `store.in_leaf` (workspace/leafclones.py), merge with the test after it. **Built**: a leaf's
   sandbox is `sandbox.leaf_box(sid, tid)` ("F1.TKT-7"), its branch `leaf/<tid>`, its clone's remote `feature`.
4. **Built.** The leaf scheduler (loop/leafwork.py): the feature's job launches a queue job per leaf (lane
   "F1/TKT-7") and waits; once none runs and none can start, the parents' reviews and the feature's round follow, as
   before. A leaf runs without the ticket-level model turn: each of its runs takes the turn only when placed on the
   GPU. A leaf another open ticket depends on stays off the Mac (workers.only_default).
5. UI check of several running leaves, settings, mock: two leaves of F1 with disjoint files run side by side.

Expected on RecipeManager's later features (5–15 leaves each): about 2× faster leaf building with the GPU's two 8b
slots, about 2.4× with the Mac on, before the features' QA rounds, which stay as they are.
