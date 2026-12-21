"""The Reviewer: a strict, read-only QA engineer who decides whether one requirement is met (PASS / FAIL /
NEEDS REVIEW), with evidence and fix instructions for the builder."""
from ..project import feature_plan, tickets
from . import access
from .briefs import req_brief
from .judge import Judge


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
                f"\n\nTHIS ROUND (test / run / static analysis):\n{self.round_info or '(not available)'}{self.rules()}")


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
