# Harness measurements

Whether a change to the harness helped, in numbers. Every change gets a row **before** it goes live (the baseline)
and the same numbers **after** it. No row, no claim.

## How it is measured

- **Headline: throughput, tickets done per minute** of a stretch of time (and its inverse, minutes per ticket).
- Source: `GET /api/projects/{pid}/metrics?since=<epoch>&until=<epoch>` (`app/domain/metrics.window`): tickets done,
  sent back by QA, failed runs, tickets given up on (FAILED, waiting for the user), runs and the share that
  finished, the share of finishes the gate refused, the model's minutes per ticket done.
- A change that targets one behaviour also gets **its own count** (events of one kind, before and after), named in
  its row.
- Verdicts: *improved*, *no change*, *worse*, *not enough data*. Under ten tickets done in a stretch, the throughput
  of that stretch is an anecdote: the verdict then rests on the change's own count, or is *not enough data*.
- Stretches are cut at deploys. Several changes in one deploy share a throughput row and cannot be told apart by it.
- Times are local (UTC+1). Instance: the recipe manager on the office PC, builder model 30B, leaf model 8B.

## Throughput per stretch (recipe manager)

| Stretch | Minutes | Done | Tickets/min | Min/ticket | Runs finished | Finishes refused | Model min/ticket | Given up |
|---|---|---|---|---|---|---|---|---|
| 20 Dec 08:00–21:41 (whole day) | 821 | 16 | 0.0195 | 51.3 | 62 % of 112 | 27 % | 37.1 | 6 |
| 21 Dec 08:19–11:19 | 180 | 4 | 0.0222 | 45.0 | 64 % of 36 | 15 % | 45.5 | 2 |
| 21 Dec 11:19–14:07 | 168 | 10 | 0.0595 | 16.8 | 57 % of 30 | 6 % | 15.7 | 3 |
| 21 Dec 14:07–15:20 | 73 | 4 | 0.0548 | 18.2 | 91 % of 11 | 0 % | 13.8 | 1 |
| 21 Dec 15:20–16:41 | 81 | 3 | 0.0370 | 27.0 | 55 % of 11 | 14 % | 21.5 | 1 |
| 21 Dec 08:19–17:21 (whole day so far) | 542 | 21 | 0.0387 | 25.8 | 64 % of 91 | 13 % | 23.0 | 9 |

Per model, 21 Dec so far: builder model 60 % of 42 runs finished, leaf model 20 % of 20 (20 Dec: 45 % of 49 and
13 % of 15).

Reading: 21 Dec runs at about twice the throughput of 20 Dec (0.039 against 0.020 tickets/min). Which change did
that cannot be told from these rows: nine deploys, small stretches, and the vendor feature's last tickets fell into
the best stretch. More tickets are given up on (9 against 6).

## Changes

| Change (commit, live since) | Its own count | Before | After | Verdict |
|---|---|---|---|---|
| A leaf model's run rewrites only its leaf's own files (`50c3544`, 21 Dec 11:19) | announced rewrites by leaf-model runs, per run | 37 in 82 runs (0.45) | 0 in 10 runs; 7 attempts refused | improved (the count); throughput: not enough data |
| A leaf model's run is not given the quality checks (`fd348e8`, 11:46) | `run_quality` calls by leaf-model runs | 136 in 91 runs | 0 in 1 run | not enough data (one leaf run since) |
| A leaf model never writes a second module of an existing name (`f38b652`, 11:46) | such writes refused | 11 refused once, then written | 0 attempts in 1 run | not enough data |
| A lane halt's branch checks run once per code state (`94e042f`, 11:46) | branch-check lines per hour | 76 | 20 | improved (the count) |
| A missing table is said for checks that import the app (`c95661e`, 14:07) | — | — | not seen on the instance | not enough data |
| With the leaf model skipped, a fresh leaf is not passed over (`5f0c9d7`, 14:07) | — | no baseline taken | — | not measured |
| A finished feature is held only where its work is merged (`49ccf0e`, 15:20) | finish gate, passes : refusals | 0 : 5 (14:49–15:20) | 10 : 8 (15:20–17:21) | improved (the count); it removed a block the 14:49 delivery caused |
| A ticket the user gives back starts on the builder model (`ed90fc2`, 16:41) | — | no baseline taken | leaf model benched since: no case | not measured. Side effect: TKT-64, mid-ladder, was FAILED at the restart |
| A ticket's own test file is never moved or deleted (`1fcc674`, 16:41) | moves undone | 1 ticket lost to it (TKT-66) | 0 attempts | not enough data |
| The QA agent sends a ticket back at most twice (`bdee92c`, 16:41) | send-backs by the QA agent per ticket | TKT-115: 5, five other tickets: 1 each | TKT-115: 1 of 2 counted | not enough data |
| Routes that are never reached are named (`8d591ff`, 17:33, epoch 1797870810) | the four tickets about `GET /api/v1/recipes/import` | 0 of 4 done; 17 runs, 95 model minutes, 376 minutes of wall time; 3 given up on | — | baseline only |
| A planner's container goes with its superseded sub-tasks (`1d7d1d0`, 22 Dec 11:22) | tickets of a designed story that can be worked on after a failed QA round | F2: 0 (TKT-22 blocked behind the failed TKT-115; the story stopped for the user at 11:04, after 38 minutes) | TKT-22 cancelled at the story's next round. The round at 13:02 sent REQ-2 back to TKT-21 and TKT-114; the lane-halt rule failed both at once (the tests the lane had halted on before), and the round at 13:05 filed REQ-2 as one bug, TKT-137, which a worker took | improved (the count: the story no longer stops with nothing to work on); throughput: 0 tickets done in F2 from 11:22 to 13:05, TKT-115 used 93 minutes and five runs on REQ-2's whole check (10 of 11 criteria fail) before it failed |
| After a compaction, reading the code again is no idling (`afd8abb`, 22 Dec 13:20) | worker runs ended as idle within 20 tool steps of a checkpoint | 25 of the 73 runs ended as idle since 18 Dec; on 22 Dec 4 of 4 (TKT-115 three times, TKT-137 80 seconds after its compaction) | — | baseline only |
| A run that a run in flight starts does not wait for a drain (not deployed yet) | drains that never emptied | 1 of 1 on 22 Dec: TKT-137 and the Verifier it had asked waited for each other, restarted after 4 minutes | — | baseline only |
| A remark made while a run is in flight stands for the next run (`5349dc0`, 22 Dec 15:08) | causes named in the note that the next run touched | TKT-137: 1 of 3 in 240 steps (the note of 13:23 was not in the 13:38 run's task) | — | not enough data (baseline only) |
| A stub's test must fail on the empty stub; a body that only raises NotImplementedError never passes; what was taken before is repaired (`24189b0`, 22 Dec 15:08) | stubs recorded as filled whose body is empty | 1 of 1 on the recipe manager (`get_matching_recipes`, "filled at step 3" at 10:33: its test expected NotImplementedError, so the leaf model's two real bodies failed it). The app answered 500 where it is called; REQ-2 cost 4 tickets and about 4.5 hours | at the restart the repair unfilled that stub and dropped its test (15:09); the new test was written in 77 s and the leaf model's first body passed it in 31 s (step 1, where it had taken three steps to a false pass) | improved (the count); throughput: not enough data (one stub) |
| The bug filed for a requirement's check answers for that check whoever else is open (`7784417`, 22 Dec 15:43) | bugs of a requirement that passed QA with its check failing | 1 of 1 since the story was continued at 15:09: TKT-137 passed at 15:30 with REQ-2 at 1 of 11 criteria (it had 10 of 11 at 15:26 and undid its own files after the unit tests failed) | — | not enough data (baseline only) |
| undo_changes says first what it takes away from a file the run edited; a check run by hand says which failing criteria are the leaf's own (`7ead434`, 22 Dec 16:39) | runs that had their own criteria passing and ended without them | 2 of 2 on 22 Dec with the working steps in a note: TKT-137 (10 of 11 at 15:26, undid 3 files, ended at 1 of 11) and TKT-21 (its 3 criteria passed at 16:08 after 4.5 min, it went on with REQ-2.4, another ticket's, and undid the file 5 times; ended failing) | 0 of 1: TKT-21's first run on it had REQ-2 at 10 of 11 at 16:53:43, was told its own criteria pass, called run_checks 4 s later and passed QA at 16:55 (12 min; no undo_changes in the run). undo_changes was answered with what goes 2 times (TKT-114 17:23, TKT-115 17:45): neither run repeated the call within 7 min; TKT-115 then went through git in the shell (next row) | improved (the count, one run); throughput: not enough data |
| A worker on a ticket never changes git's state in the shell (`f5818c8`, 22 Dec 18:08) | files taken back through git by a worker | 1 on 22 Dec: TKT-115, refused undo_changes on a file four other tickets had changed, ran `git checkout HEAD -- src/app/main.py` at 17:52 with REQ-2 at 10 of 11; 6 criteria failed after it and the run ended at the step limit | — | not enough data (baseline only) |
| Spaces at the end of a line are no change of a signature (`0a1f68e`, 22 Dec 18:13) | finishes refused for a signature that differs only in such spaces | 3 of 3 finishes of TKT-115's run of 17:57 (REQ-2 11 of 11, REQ-4, tests and run passing; a merge had left one space more on two empty docstring lines) | — | not enough data (baseline only) |
| The authors delete a draft (delete_file), and no example is saved into a second requirement (`67ef168`, 22 Dec 18:28) | renames that leave the requirement in two files | 1 of 1 (RecipeManager2, 18:22: `handle-recipe-details.md` and `label-a-recipe.md` with the same four examples; the chat had no tool to take a file away) | — | not enough data (baseline only) |
| A Verifier that owes a check cannot finish without one; a requirement file's missing check is asked for again (`bce2753`, 22 Dec 19:03) | requirements left without a check after the first writing of checks | 2 of 8 (RecipeManager2, 18:36–18:51: REQ-1 after two refused registrations of `assert True`, REQ-8) | 0 of 8: after the restart REQ-1 and REQ-8 were asked for again and registered in 78 s and 85 s | better (one project) |
| base and dev playbooks are run when they are saved (same commit) | playbook saves that failed only afterwards, in the background | 2 of 3 saves of dev.yml (RecipeManager2: `python3-distutils`, `firefox`); the DevOps run took 217 s and 32 calls | — | not enough data (baseline only) |
| The Architect's plan is saved without standard-library modules in its setup (same commit) | plans whose setup failed on such a module | 1 of 1 (RecipeManager2: `pip install fastapi uvicorn sqlite3 pytest coverage`; plan repair corrected it in 10 s) | — | not enough data (baseline only) |
| A function the skeleton left for a story must be reached from an entry point: refused at the designer's finish, a gap of the design, and a story designed without it is designed once more (`b8e92c5`, 22 Dec 19:39) | stubs of the story filled | 0 of 6 (RecipeManager2 F1, 19:15–19:31: the 6 endpoints were stubs, the 6 service functions they pass on to stayed placeholders; the first stub went through all six steps in 7.5 min, and the story fell back to 6 tickets "REQ-n fails QA") | the repair ran at the restart: story 1 went from 6 to 11 stubs in one designer run of 6.5 min (two refused finishes), fills not seen yet | not enough data |
| At the dispute step the designer is asked too when the stub's last body fails the Verifier's revised test (same commit) | disputes at step 5 in which the designer was asked | 0 of 2 (RecipeManager2: the Verifier wrote its file again with the same status codes, 400 where the signature makes the framework answer 422) | — | not enough data (baseline only) |
| No copy of the requirements in a project's repo: `.loopsmith/REQUIREMENTS.md` and `requirements.json` are not written and are removed where they are (`ab3533e`, 22 Dec 19:53) | places in the repo that hold a requirement | 3 (its file, and two copies written again at every save) | 1 | not a throughput change; tickets per minute not measured |
| A stub's test is registered only when every failing case stops at an empty stub; tests taken before are tried once against that (`eac5095`, 22 Dec) | tries lost to a test no body can pass | 3 of 3 (RecipeManager2, RecipeService.create_recipe, 19:52–19:54: two of its six cases build a recipe the model class refuses) | — | not enough data (baseline only) |
| A try of a stub that a restart or a stop cut is made again at the same step; a dispute a killed engine left open is closed at the start (`2f6117e`, 22 Dec) | steps of a ladder lost per restart in a try | 1 of 6 (the step in flight counted as tried; in the dispute step the stub went to the user) | — | not enough data (baseline from the code, no case counted) |
| The gate of a stub runs its test as it was registered; a revision the Verifier does not get registered is put back (`4f18f72`, 22 Dec) | stubs filled against a test that was weakened without a registration | 1 of 1 filled (RecipeManager2, RecipeService.create_recipe, 20:07: four of six cases emptied in the dispute, register_check refused 4 times, the file stayed) | — | not enough data (baseline only) |
| A stub's builder and the author of its test are shown the classes of the system: fields, `__init__`, short decorated methods (this commit, 22 Dec) | stubs filled at the first call | 0 of 3 filled (RecipeManager2 F1, 19:52–20:16: filled at steps 5, 4 and 4, each after three single calls that used names nobody had written) | — | not enough data (baseline only) |

Changes before 21 Dec 11:19 have no row: no baseline was taken for them.

## The stub loop with the real models (throwaway project, not the instance)

A small Python library ("Pantry": five stories, pure functions) built by a throwaway engine on the office PC with
`STUB_LOOP` on, designer model 30B, leaf model 8B, no sandbox. The headline is stubs filled per minute of the stories'
own time (the architecture feature is built from tickets and is not counted in it).

| Run (commit) | Architecture (F0) | Stubs designed | Filled | At the first call | Stubs/min | Waiting for the user | Stories ended by fallback tickets |
|---|---|---|---|---|---|---|---|
| 22 Dec 06:05–08:48, paused 06:24–06:37 (`42041ee`) | 55 min; one ticket implemented the whole library | 2 (two of four stories had nothing left to design) | 0 of 2 | 0 % | 0 | 2 | 4 of 4, 15 tickets in about 130 min |

| 22 Dec 09:28–10:00, stopped by me (`672f7a4`, no switch, plus the import by code) | 11 min from the start of the build, of which the one skeleton ticket 4 min | 1 (two of three stories: the designer implemented the functions itself, 0 stubs) | 1 of 1, at step 4 | 0 % | 0.6 in its story | 0 | 0 of 3; 3 of 8 requirements met after 26 min |

The same two stubs as run 1, alone, on the code of `672f7a4` (a script that calls the ladder directly, the model
server shared with another run): `merge_recipes` filled at step 3 after 194 s, `scale_recipe` at step 4 after
1019 s with one dispute of its test, 2 of 2 filled, 0 at the first call. Run 1 filled 0 of 2.

What the second run showed: the designer (30B) wrote the body of `convert_quantity` and of `round_quantity` itself,
linked no entry point and finished, in 2 of 3 stories. The story then passed its acceptance test on code no stub
test had seen. Change: the designer's finish is refused while a function it added has a body of more than five
lines or a requirement has no entry point, and code empties what is left. Not measured yet with the real models.

The first run from requirement files and a system file (six requirement files in five stories and `pantry.md`,
agreed through the API; `10b4abe`, which has the designer's finish check; stopped by me at 10:25 for the instance):

| Part | Time | What happened |
|---|---|---|
| Start to the end of the skeleton (F0) | 2.6 min (plan 0.7, one ticket 1.8) | no Thinker and Realist run: the requirements are the files |
| Story 1, one requirement | 7.8 min | designer 4.6 min in two runs (4 refused finishes: a body of 17 and of 18 lines, twice no entry point); 1 of 1 stub filled at the first call by the 8B; the requirement passed and its file says `done` |
| Story 2, two requirements | not finished after 12.8 min | designer 6.7 min in two runs (6 refused finishes: a body, then no entry point, which it tried to link by the file's path); 2 stubs, 1 filled at step 3, 1 at step 4 when stopped |

Stubs filled: 2 of 3 in 20.6 minutes of the stories' time, 0.1 per minute; at the first call 1 of 3. Without the
check the same model left 0 stubs in 2 of 3 stories (run 2). What the run showed, changed in `0c3f276` and not
measured yet: `link_entry_point` refused a requirement named by its file's path (8 of the 10 refused finishes ended
there), and the designer read "make it a stub" of a placeholder as "implement it" (the first finish of every design
run).

What the first run showed, and what `c89958c` changed for each:

| Finding | Count in the first run | Change |
|---|---|---|
| `Dict` used without an import: the tests pass, the typecheck fails; a worker with tools added the import twice and it was dropped with the rest of its file | 5 of 5 tries of `merge_recipes` | the worker's imports are kept; an import the typecheck names is added by code; a body may import |
| The locked test assumed a rule the stub does not state (a recipe "for 2 servings"); the worker said so, was refused the dispute skill at step 4, and never called the tool at step 5 | 5 of 5 tries of `scale_recipe`; the one-call steps took about 40 s, the two worker steps 17 min | dispute tools from step 4; at step 5 code asks the Verifier and the designer; the two skills forbid the assumption |
| The architecture feature implemented the stories' functions | 2 of 4 stories without a stub | the architecture ticket of such a project is told to leave them out |
| The gate's output said every failed comparison twice and lost the first failure | every failed try | `-rN` |
