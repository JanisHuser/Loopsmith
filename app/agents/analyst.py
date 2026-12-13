"""The codebase analyst: reads an existing repository before any other work and writes down what it is (purpose,
stack, layout, entry points, architecture, tests, conventions, where new code goes). app/loop/analysis.py saves the
result as a project note that every later agent reads; the planner treats the architecture it describes as fixed."""
from ..core import store
from . import base
from .runtime import run_agent
from .tools import ToolBox

TOOLS = ["list_files", "read_file", "search", "run_command", "save_analysis", "finish"]


def analyse(pid: str, inventory: str, should_stop=lambda: False, meter: dict | None = None) -> tuple[dict, str]:
    """One analyst run. Returns the agent result and the analysis it saved ("" when it saved none)."""
    p = store.load(pid)
    saved: dict = {}

    def save_analysis(content):
        text = str(content).strip()
        if len(text) < 200:
            return "error: the analysis is too short. Describe every section, with file paths, then save again."
        saved["text"] = text
        return "saved; now call finish"

    tb = ToolBox(store.workspace(pid), "reviewer", TOOLS, hooks={"save_analysis": save_analysis},
                 guard=True)
    task = (f"Project: {p['name']}\n{p.get('description') or ''}\n\nRepository: {(p.get('repo') or {}).get('url')}"
            f"\n\nINVENTORY (every tracked file was counted):\n{inventory}\n\n"
            f"Read the codebase and save your analysis.")
    res = run_agent(pid, "analyst", base.system(pid, "codebase-analysis"),
                    task, tb, should_stop=should_stop, meter=meter, max_steps=60)
    return res, saved.get("text", "")
