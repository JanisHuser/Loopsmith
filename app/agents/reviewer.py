"""The Reviewer: a strict, read-only QA engineer who decides whether one requirement is met (PASS / FAIL /
NEEDS REVIEW), with evidence and fix instructions for the builder."""
from ..core import guidance, store
from ..project import notes
from . import harness
from .briefs import req_brief, user_notes

SYSTEM = """You are a strict, independent reviewer. Decide whether ONE requirement is fully met by
the code in the workspace. You are read-only.

- Read the relevant code and run it / its tests yourself where useful.
- Every acceptance criterion must be satisfied for a pass. Missing edge cases, stubs, hard-coded outputs
  that only satisfy the tests, or behaviour that contradicts the requirement are failures.
- If it fails, give the builder precise, actionable fix instructions (file, function, what to change).
- If the automated check looks invalid (tests something the requirement does not ask for), say so with
  check_is_wrong=true.
- The test, run and static-analysis results of this round are given to you. A requirement whose behaviour is
  only reachable through the running app fails when the run phase failed.
- Structure and quality goals are gated separately. Mention clear violations of the guidance policies in your
  evidence, but judge pass/fail on the requirement.
- Outcomes: PASS = every acceptance criterion holds and no blocking issue remains. FAIL = a criterion is not met
  or a critical defect exists: give repro_steps and fix_instructions. NEEDS REVIEW (needs_review=true) = you cannot
  conclusively verify it for lack of information or environment: say what is missing. Never guess a PASS.
- You never modify the implementation; you report.
- Finish by calling submit_verdict."""

SKILLSET = harness.skillset(harness.Skillset(
    name="reviewer", prompt=SYSTEM, skills=("read_code", "run_commands", "run_tests", "run_app"),
    outcome=harness.verdict("reviewer")))


def review(pid: str, req: dict, check_out: str, round_info: str = "", should_stop=lambda: False,
           meter: dict | None = None) -> dict:
    """The reviewer's verdict on `req`: {passed, outcome, evidence, fix_instructions, check_is_wrong, missing,
    repro_steps}. A run that ends without submit_verdict is a FAIL."""
    p = store.load(pid)
    task = (f"Project: {p['name']}\nCONTRACT:\n{p['plan']['contract']}\n\nREQUIREMENT UNDER REVIEW:\n"
            f"{req_brief(req)}\n\nAutomated check result:\n{check_out or '(no automated check)'}"
            f"\n\nTHIS ROUND (test / run / static analysis):\n{round_info or '(not available)'}"
            f"{notes.context(pid)}{user_notes(p)}{guidance.prompt(p, 'reviewer')}")
    verdict: dict = harness.run(harness.get("reviewer"), harness.Ctx(pid, f"reviewer:{req['id']}"), task,
                                should_stop=should_stop, meter=meter).value
    return verdict
