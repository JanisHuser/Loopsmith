"""The Reviewer: a strict, read-only QA engineer who decides whether one requirement is met (PASS / FAIL /
NEEDS REVIEW), with evidence and fix instructions for the builder."""
from ..domain import checks, criteria
from ..project import feature_plan, tickets
from . import access
from .briefs import req_brief
from .judge import Judge

VERDICT_REFUSALS = 2  # so often a FAIL that names no criterion is sent back; then it stands as it is


class Reviewer(Judge):
    """Its verdict on `req`: {passed, outcome, evidence, fix_instructions, check_is_wrong, missing, repro_steps,
    tickets}."""
    name = "reviewer"
    skills = ("review-requirement",)
    tools = ("list_files", "read_file", "search", "run_command", "run_tests", "run_app", "submit_verdict")

    def __init__(self, pid: str, req: dict, check_out: str, round_info: str = "", **kw):
        super().__init__(pid, **kw)
        self.role = f"{self.name}:{req['id']}"
        self.req, self.check_out, self.round_info = req, check_out, round_info
        self.refused = 0  # FAILs sent back for naming no criterion, over all runs of this verdict

    def make_toolbox(self, **limits):
        tb = super().make_toolbox(**limits)
        tb.verdict_gate = self.check_verdict
        return tb

    def check_verdict(self, verdict: dict) -> str:
        """Why a FAIL is not taken as it is ('' when it is): it names none of the requirement's criteria. A small
        reviewer failed the recipe manager's REQ-4 twice over lint errors and directory names ("the structure and
        quality goals are not met") while it said itself that every criterion was covered; four finished tickets
        went back to their workers with "fix the lint errors". A FAIL says which criterion is not met."""
        ids = criteria.ids(self.req)
        if verdict["outcome"] != "FAIL" or verdict["check_is_wrong"] or not ids or self.refused >= VERDICT_REFUSALS:
            return ""
        said = " ".join([verdict["evidence"], verdict["missing"], verdict["fix_instructions"], *verdict["repro_steps"]])
        if checks.named(said) & set(ids):
            return ""
        self.refused += 1
        return (f"error: verdict not taken: a FAIL names the acceptance criterion that is not met (one of "
                f"{ids[0]} to {ids[-1]}) and says what the code does instead of what that criterion asks. "
                f"Structure, lint, type, coverage, duplication and security findings are gated separately: they are "
                f"never a reason to fail a requirement and never part of your fix instructions. Call submit_verdict "
                f"again: name each criterion that is not met (an app that does not start or import meets none of "
                f"them: name the first one and quote the error). Only when you have seen every criterion hold is "
                f"the verdict passed=true.")

    def built_by(self) -> str:
        """The finished tickets that built the requirement, for the verdict to name those that must change."""
        p = self.project
        done = [t for f in p["plan"].get("features") or [] for t in tickets.owners(p, f["id"], self.req["id"])
                if t["status"] == "done" and t["type"] != "bug"]
        return "\n- ".join(["\n\nTICKETS THAT BUILT IT:", *(f"{t['id']}: {t['title']}" for t in done)]) if done else ""

    def task(self) -> str:
        p = self.project
        others = feature_plan.others_work(p["plan"], [self.req["id"]])
        return (f"Project: {p['name']}\nCONTRACT:\n{p['plan']['contract']}\n\nREQUIREMENT UNDER REVIEW:\n"
                f"{req_brief(self.req)}{others}{self.built_by()}\n\n"
                f"Automated check result:\n{self.check_out or '(no automated check)'}"
                f"\n\nTHIS ROUND (test / run):\n{self.round_info or '(not available)'}{self.rules()}")


class BodyReviewer(Judge):
    """Its verdict on the bodies that serve one requirement. requirement: its path (<story>/<name>); stubs: file and
    name of each. The verdict names the failed stubs in `tickets`."""
    name = "reviewer"
    skills = ("review-bodies",)
    tools = ("list_files", "read_file", "search", "run_command", "run_tests", "submit_verdict")

    def __init__(self, pid: str, requirement: str, stubs: list[str], **kw):
        super().__init__(pid, **kw)
        self.role = f"{self.name}:{requirement}"
        self.requirement, self.stubs = requirement, stubs

    def task(self) -> str:
        file = self.workspace() / access.REQUIREMENTS / f"{self.requirement}.md"
        return (f"Project: {self.project['name']}\n\nREQUIREMENT ({self.requirement}):\n"
                f"{file.read_text(errors='replace').strip()}\n\nSTUBS THAT SERVE IT:\n"
                + "\n".join(f"- {s}" for s in self.stubs) + self.rules())
