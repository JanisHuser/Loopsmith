"""The codebase analyst: reads an existing repository before any other work and writes down what it is (purpose,
stack, layout, entry points, architecture, tests, conventions, where new code goes). app/loop/analysis.py saves the
result as a project note that every later agent reads; the planner treats the architecture it describes as fixed."""
from .base import ToolAgent


class Analyst(ToolAgent):
    name = "analyst"
    skills = ("codebase-analysis",)
    tools = ("list_files", "read_file", "search", "run_command", "save_analysis", "finish")
    guard = True
    max_steps = 60

    def __init__(self, pid: str, inventory: str, **kw):
        super().__init__(pid, **kw)
        self.inventory = inventory
        self.saved = ""

    def hooks(self):
        return {"save_analysis": self.save_analysis}

    def save_analysis(self, content) -> str:
        text = str(content).strip()
        if len(text) < 200:
            return "error: the analysis is too short. Describe every section, with file paths, then save again."
        self.saved = text
        return "saved; now call finish"

    def task(self) -> str:
        p = self.project
        return (f"Project: {p['name']}\n{p.get('description') or ''}\n\nRepository: {(p.get('repo') or {}).get('url')}"
                f"\n\nINVENTORY (every tracked file was counted):\n{self.inventory}\n\n"
                f"Read the codebase and save your analysis.")

    def analyse(self) -> tuple[dict, str]:
        """The agent result and the analysis it saved ("" when it saved none)."""
        return self.run(), self.saved
