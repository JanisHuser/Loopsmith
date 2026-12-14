"""CompanyGraph (https://github.com/companygraph): a company's knowledge as Markdown entities in git.

Loopsmith borrows what a product must do (requirements, use cases) and why (rules, decisions, terms), and gives back
which requirements are met, with the test that shows it. Nothing is written into the instance it reads.
"""
from typing import ClassVar

from app.core.plugins import Import, Option, Plugin, Run

from . import graph, instance, reading, writing


class CompanyGraph(Plugin):
    title = "CompanyGraph"
    description = ("Takes requirements and use cases from a CompanyGraph model, tells the agents the rules, decisions "
                   "and terms behind them, and writes back which requirements are verified and by which test.")
    folder = "docs/companygraph"
    options: ClassVar = {
        "instance": Option("Instance", "", "Where the model is: a folder of this project (empty: its top level), a "
                           "folder on the machine Loopsmith runs on, or the https address of a git repository"),
        "product": Option("Product", "", "Take only what is about this product, by its name in the model; empty: "
                          "everything"),
    }

    def _scope(self, run: Run) -> reading.Scope | None:
        root = instance.locate(run.options["instance"], run.workspace)
        return reading.Scope(graph.read(root), run.options["product"]) if root else None

    def read(self, run: Run) -> Import:
        instance.refresh(run.options["instance"])
        scope = self._scope(run)
        if scope is None:
            raise ValueError(f"no model/ folder in {run.options['instance'] or 'the project'}")
        return reading.to_import(scope)

    def context(self, run: Run, role: str) -> str:
        scope = self._scope(run)
        return reading.context(scope) if scope else ""

    def write(self, run: Run) -> dict[str, str]:
        return writing.files(run, self.folder)


plugin = CompanyGraph()
