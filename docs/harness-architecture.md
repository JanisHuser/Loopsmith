# Harness architecture (redesign proposal)

Status: phases 1 (stop the loops) and 2 (providers) are implemented; what is still open here (§5) is taken up by `build-loop-redesign.md`. Phase 3 (skills) is implemented differently from section 4: every agent is a class on one base agent (`app/agents/base.py`), and skills are `app/skills/<group>/<name>/SKILL.md` files that a run starts with or loads on the way; `CLAUDE.md` describes it. 4–5 are proposals. Providers live in `app/core/providers/` (not `app/providers/`), so `core` stays the bottom layer. Covers the adaptations asked for:

- keep: tickets and swimming lanes (feature lanes, work queue, per-feature clones);
- fix: the Scrum Master, tickets that do more than one thing, failing tickets that loop forever;
- add: an abstraction of an agent as **skills / skillsets** (abstract, extensible), a **Scrum Master made of code**
  (measurable), **several AI systems** (providers) behind one interface, and a clean layering.

## 1. What is wrong today (findings)

### Failing tickets loop forever

Every budget in the ticket lifecycle is reset by another path, so no counter ever reaches its limit:

| Counter | Limit | Reset by | Effect |
|---|---|---|---|
| `attempts` (worker runs) | `TASK_MAX_RETRIES` | `tickets.qa_fail` sets it to 0 | run → QA fail → run → … never hits the retry limit |
| `qa_fails` | `TICKET_QA_MAX_FAILS` | `tickets.qa_pass` sets it to 0 | feature QA reopens a done ticket, ticket QA passes it, feature QA fails it again: endless |
| bug tickets | none | `tickets.file_bug` calls `qa_fail(...)` **without** `max_fails` (0 = no limit) | a gate bug that keeps failing is sent back forever |
| same-reason count | `TICKET_SUPERVISE_AFTER` | `tickets.diagnosed` | diagnose → 3 fails → diagnose → … |
| feature rounds | `FEATURE_MAX_ITERATIONS` | user "continue" grants a fresh budget | unbounded across continues |
| hardening | `MAX_ITERATIONS` | `features.schedule` sets `max_iterations = iteration + MAX_ITERATIONS` | every pass through scheduling extends it |

There is also no **progress check**: a round whose failure set equals the previous round's, with no code change
that touched it, is treated like any other round.

### The Scrum Master does not work

`agents/scrum_master.py` is only a planning prompt; whether a backlog is good is not checked beyond "story id
exists, dependencies exist". The actual scrum mastering (who takes what, when to retry, when to give up, when to
split, when to escalate) is spread over `tickets.py` (747 lines), `loop/features.py` (397 lines),
`loop/supervision.py`, `loop/ticket_qa.py` and `loop/finish_gate.py`, with status changes attributed to
"scrum-master" but no module that owns them. Nothing is measured.

### Tickets do more than one thing

The only rule is prose in the prompt ("one focused worker session"). `create_ticket` accepts any number of
requirements, any acceptance list, any title. A supervisor verdict `too_big` produces a comment, never a split.

### Agents are ad hoc

12 call sites build `SYSTEM` + `ToolBox(mode, names, hooks)` + `run_agent(...)` by hand and parse the terminal
tool's JSON themselves. Tool permissions are a string mode (`builder` / `verifier` / `reviewer`) plus a
`writable` set plus hooks. There is no way to add an agent or a capability without editing several modules.

### One AI system only

`core/llm.py` speaks OpenAI-compatible `/chat/completions` to the workers in `core/workers.py`. Tool-call parsing
for small local models (`parse_text_tool_calls`) is mixed into the transport. Another provider (Anthropic,
OpenAI, Ollama native, a CLI agent such as Claude Code) cannot be added without touching the core.

## 2. Target layering

```
app/
  core/          config, store, events, usage                           (no LLM, no loop)
  providers/     AI systems: one adapter per provider, a registry, routing
  harness/       the agent runtime: Skill, Skillset, Agent, ToolBox, runtime loop, budgets, results
  skills/        the concrete skills (planning, coding, qa, review, diagnosis, devops, design, …)
  project/       project data and rules (tickets model, requirements, …)  (no LLM)
  workspace/     repo, sandboxes, phases                                  (no LLM)
  scrum/         the Scrum Master as code: ticket state machine, budgets, scheduling, splitting, metrics
  loop/          orchestration: pipeline, features (lanes), delivery — calls scrum and skills
  chat/ api/ static/
```

Import rule: `core ← providers ← harness ← skills`; `project, workspace` never import `harness/skills/scrum/loop`;
`scrum` imports `project` and calls skills only through `harness.run(...)`; `loop` drives `scrum`.

## 3. AI systems: `app/providers/`

```python
class Provider(Protocol):
    name: str                                    # "openai_compat", "anthropic", "ollama", "claude_code", "mock"
    capabilities: Capabilities                   # native_tools, text_tools, streaming, max_context, vision, cost
    def complete(self, req: CompletionRequest) -> Completion: ...   # one model call
    def health(self) -> Health: ...

@dataclass
class CompletionRequest:  messages, tools (neutral ToolSpec list), model, max_tokens, temperature, stop
@dataclass
class Completion:         text, tool_calls (neutral), usage (in/out tokens, cost), finish_reason, raw
```

- **Neutral message and tool format** inside Loopsmith; each adapter maps to its wire format (OpenAI tools,
  Anthropic `tool_use` blocks, text-XML tool calls for small local models).
- Text tool-call parsing moves out of the transport into a `ToolCallCodec` the adapter picks by capability.
- **Routing**: a `providers.route(skill, role) -> Endpoint` decides which provider/model a skill runs on, from
  settings (e.g. planning on a large hosted model, coding on the local GPU, QA on a third). The current worker pool
  (`core/workers.py`: load, up/down, several servers) becomes the `openai_compat` adapter's endpoint pool.
- Settings: one `PROVIDERS` section in `config.FIELDS` (provider list with keys as `secret`), and a
  `SKILL_ROUTES` select per skill. Usage/cost is recorded per provider.
- The mock LLM becomes the `mock` provider (still an HTTP fake for manual runs; unit tests use an in-process fake
  provider).

## 4. Skills and skillsets: `app/harness/` + `app/skills/`

An agent run is **a skillset applied to a task**. A skill is the unit of capability:

```python
@dataclass(frozen=True)
class Skill:
    name: str                      # "edit_code", "run_tests", "read_code", "plan_backlog", "judge_requirement"
    instructions: str              # the prompt fragment it contributes
    tools: tuple[ToolSpec, ...]    # tools it brings (schema + handler factory)
    permissions: Permissions       # read / write paths, may_run_commands, may_ask_user, locked paths
    context: Callable[[RunContext], str] | None = None   # context block it adds (code tree, contract, ticket, …)

@dataclass(frozen=True)
class Skillset:                    # what used to be "an agent"
    name: str                      # "worker", "qa", "planner", "supervisor", …
    role: str                      # identity sentence of the system prompt
    skills: tuple[str, ...]        # composed skills; permissions = union, checked by the ToolBox
    outcome: Outcome               # terminal tool + typed result schema + validator
    budget: Budget                 # max_steps, rounds, tokens, wall time

def run(skillset, task: Task, ctx: RunContext) -> RunResult   # ok | refused | out_of_budget | stopped, typed output,
                                                               # report, usage, steps, failure keys
```

- **Abstract**: the runtime (today's `agents/runtime.py`: compaction, checkpoints, nudges, repeat detection) runs
  any skillset; it never knows which agent it is.
- **Extensible**: a skill or skillset is registered (`registry.skill(...)`, `registry.skillset(...)`). New ones are
  a module in `app/skills/`, or declarative per project (`.loopsmith/skills/<name>.md` with front matter:
  instructions, tools from the built-in tool catalogue, permissions). Projects can add skills to a skillset
  (e.g. "use our ORM conventions") without code.
- Permissions replace the `builder` / `verifier` / `reviewer` modes and the `writable` set; `.loopsmith/` stays
  locked unless a skill grants it.
- Typed outcomes replace each agent's own `json.loads(res["result"])`.
- The current agents map onto skillsets: builder → `worker`, reviewer/qa → `qa`, verifier → `check_writer`,
  scrum_master → `planner`, supervisor → `diagnostician`, devops, designer, merger, analyst, architect, thinker,
  realist, chat agents (chat mode of the same runtime).

## 5. The Scrum Master as code: `app/scrum/`

The LLM only **proposes** (a backlog, a split, a diagnosis). Everything else is deterministic, tested code.

### 5.1 Ticket state machine (`scrum/states.py`)

One transition table; every status change goes through `scrum.transition(ticket, event)`; illegal transitions
raise. Events: `plan`, `take`, `submit`, `run_failed`, `qa_pass`, `qa_fail`, `reopen`, `split`, `escalate`,
`answer`, `cancel`.

### 5.2 Budgets that never reset (`scrum/budgets.py`)

- Per ticket: **lifetime attempts** (worker runs of any kind), counted only up; QA pass does not reset it.
  Separate "since last diagnosis" counters are views, not budgets.
- Per ticket, a **progress rule**: an attempt counts as progress only if the failure keys changed or shrank.
  N attempts without progress → `escalate` (split, diagnose once, or ask the user) — never another plain retry.
- Per feature: lifetime QA rounds; "continue" by the user is recorded as an explicit budget grant with an amount,
  visible in the history, not a silent reset.
- Per project: hardening rounds fixed when hardening starts.
- Bugs use the same budgets as every other ticket.

Escalation ladder (fixed order, each step once): retry → diagnose → split (if `too_big` or acceptance has more
than one target) → ask the user → `failed`. A `failed` ticket never re-enters the queue by itself.

### 5.3 One thing per ticket (`scrum/backlog.py`)

`create_ticket` validates measurable rules and refuses with the reason, so the planner corrects itself:

- exactly one deliverable: one requirement **or** one planned task (containers may group several);
- acceptance: 1..5 items, each checkable ("Done when …"), all about that deliverable;
- declared files to touch: at most `TICKET_MAX_FILES` (default 3);
- title: one verb phrase (no "and" / "," joining deliverables);
- dependencies: exist, acyclic, direct only (exists today).

The backlog as a whole is checked before work starts: every requirement / planned task of the feature is covered
by exactly one leaf. Gaps or overlaps go back to the planner (bounded retries), then the existing fallback.

### 5.4 Metrics (`scrum/metrics.py`)

Recorded per ticket and rolled up per feature and project, shown on the Lanes and Usage pages:
first-pass QA rate, attempts per ticket, rework rate (done → reopened), escalations by step, stuck tickets,
tokens and wall time per ticket, cycle time, planner refusals. These are the numbers that tell whether a harness
change helped.

## 6. Loop (`app/loop/`)

`features.py` keeps lanes and scheduling only; the per-ticket work (`_work`, `_worker`, `_qa`, `_instruction`)
moves into `scrum/` (`scrum.work_next(feature)`), which calls the `worker` and `qa` skillsets through
`harness.run`. `tickets.py` is split into the model (`project/tickets.py`: data, queries, comments) and the rules
(`scrum/`).

## 7. Migration plan

Each phase ships on its own, keeps the suite green, and keeps the mock run working.

1. **Stop the loops** (small, highest value): lifetime ticket budgets, progress rule, bounded bugs, bounded
   feature continues and hardening, escalation ladder. Tests for each loop found in §1.
2. **Providers**: `app/providers/` with `openai_compat` (today's code, worker pool) and `mock`; neutral message /
   tool format; `core/llm.py` becomes a thin facade. Then `anthropic` as the second adapter, routing per skill.
3. **Harness + skills**: `Skill`, `Skillset`, `run`, permissions, typed outcomes; move `runtime.py` and
   `tools.py` under `harness/`; migrate agents one at a time (supervisor and reviewer first, builder last).
4. **Scrum Master as code**: state machine, backlog validation (one thing per ticket), splitting, metrics; move
   ticket rules out of `tickets.py` and ticket work out of `features.py`.
5. **Declarative project skills** (`.loopsmith/skills/*.md`) and the Settings UI for providers and routes.

## 8. Open questions

- Which AI systems first after OpenAI-compatible: Anthropic API, OpenAI, Ollama native, a CLI agent (Claude Code /
  Codex) as a whole-ticket worker?
- Should a CLI agent count as a provider (model calls) or as a skillset runner (it brings its own loop and tools)?
  Proposal: the latter, behind the same `run(skillset, task) -> RunResult` interface.
- Defaults for `TICKET_MAX_FILES` and the acceptance item limit.
