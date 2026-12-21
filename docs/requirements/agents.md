# Agents and code (proposal)

Status: proposal, nothing implemented. Part of the architecture change, see `README.md`.

What changes for today's agents, and where the new code goes.

## Agents

| Agent | Change, in projects Loopsmith starts itself |
|---|---|
| Scrum Master (ticket planning) | removed: tickets are derived from the stubs |
| Ticket QA | removed for code tickets; stays for UI tickets |
| Supervisor | fallback only |
| Merger | fallback only (shared files such as route registries) |
| Builder | stays, loses `split-ticket` |
| Architect | becomes system architect and designer |
| Verifier, Reviewer, Exploiter, DevOps, PlanRepair | stay |
| Thinker, Realist, UI designer, Analyst, chats | unchanged |

"Designer" always means the new agent that writes stubs. The agent that draws mockups is the "UI designer", never
the designer; its module `agents/designer.py` becomes `agents/ui_designer.py`.

What was built from the earlier harness proposal stays: providers, one base agent, skills as `SKILL.md` files,
budgets that never reset.

## Where it goes

- `project/`: the stub plan (what stubs exist, which depend on which, which are filled, which entry point serves
  which requirement).
- `agents/`: the designer; the Architect narrowed to systems.
- `workspace/`: reading stubs from the code, the per-ticket gate.
- `loop/`: tickets from the stub plan; `ticket_qa`, `finish_gate`, `supervision` and `fixing` shrink.
