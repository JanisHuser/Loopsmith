"""Feature-based build: one architecture sprint for the whole system, then features are built one at a time.
 
S0 builds the walking skeleton of the complete system from the contract (layout, interfaces, wiring, test
harness, run commands). Each feature is then built on top of it:
  1. writes the acceptance checks for its own requirements (against the real architecture),
  2. builds its tickets on branch loopsmith-ai/feature/<feature-name>/<goal>, each ticket on its own branch
     loopsmith-ai/ticket-<n>/<title> merged back into the feature branch,
  3. verifies its requirements plus those of earlier features (regressions) on the feature branch and runs fix
     iterations (each fix on its ticket's branch), at most SPRINT_MAX_ITERATIONS verification rounds; what still
     fails is carried over,
  4. when it ends (done or carried over), is merged into development and delivered to the remote
     (app/loop/delivery.py). Nothing else reaches the remote.
After the last feature the normal whole-project loop runs as hardening (all requirements, all gates).
 
Work inside a feature runs through the ticket pool (app/project/tickets.py): the Scrum Master agent
(app/agents/scrum_master.py) plans the feature into tickets, builders take them one at a time (one commit each),
QA reopens the tickets of every failing requirement (a failure no ticket owns, such as a gate, becomes a bug),
and what is not done when the feature ends is failed.
 
The rules of the sprint plan (normalize, assign_new, scope, ...) are in app/project/sprint_plan.py; this module
drives the features.
"""
from ..agents import scrum_master
from ..agents.briefs import existing_code
from ..core import config, guidance, store
from ..project import tickets
from ..project.sprint_plan import (FUNCTIONAL_GATES, assign_new, carry_over, number, pending, scope, summary,
                                   task_instruction)
from ..workspace import branches
from . import acceptance, build, delivery, fixing, pipeline, runner, verify


def _save_sprint(pid: str, sid: str, **fields) -> dict:
    p = store.load(pid)
    for s in p["plan"]["sprints"]:
        if s["id"] == sid:
            s.update(fields)
    store.save(p)
    return p


def run(pid: str, stop_ev) -> bool:
    """Run every sprint that is not finished yet, then hand over to the hardening loop. False when a sprint failed
    QA and the loop stopped for the user (SPRINT_ON_FAIL=stop)."""
    p = store.load(pid)
    before = len(p["plan"]["sprints"])
    assign_new(p["plan"], [r["id"] for r in p["requirements"]], p.get("stories") or [])
    if len(p["plan"]["sprints"]) > before:
        store.save(p)
    ran: set[str] = set()