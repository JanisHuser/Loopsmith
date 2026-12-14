"""GitHub issues as tickets: the open issues with a label go onto the board of the feature being built. Read-only: no
issue is changed or closed.

The label is the safety catch. Anyone may open an issue on a public repository and its text reaches agents that write
code, but only people with triage rights can label one.
"""
from typing import ClassVar

from app.core.plugins import Import, Option, Plugin, Run, Ticket
from app.workspace import github

TYPES = {"bug": "bug", "enhancement": "story", "documentation": "chore"}  # GitHub's own labels


class GitHubIssues(Plugin):
    title = "GitHub issues"
    description = "Takes the labelled open issues of the project's GitHub repository as tickets. Changes no issue."
    options: ClassVar = {
        "label": Option("Label", "loopsmith", "only issues with this label; give it to those you have read")}

    def read(self, run: Run) -> Import:
        url = (run.project.get("repo") or {}).get("url") or ""
        label = run.options["label"]
        if not url:
            raise ValueError("the project has no GitHub repository")
        if not label:
            raise ValueError("set the label that marks the issues to take")
        return Import(tickets=[_ticket(i) for i in github.issues(url, label)])


def _ticket(i: dict) -> Ticket:
    names = [x["name"].lower() for x in i.get("labels") or []]
    return Ticket(key=str(i["number"]), title=i["title"], type=next((TYPES[n] for n in names if n in TYPES), "task"),
                  description=f"{(i.get('body') or '').strip()}\n\nGitHub issue: {i['html_url']}".strip())


plugin = GitHubIssues()
