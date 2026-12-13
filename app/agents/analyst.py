"""The codebase analyst: reads an existing repository before any other work and writes down what it is (purpose,
stack, layout, entry points, architecture, tests, conventions, where new code goes). app/loop/analysis.py saves the
result as a project note that every later agent reads; the planner treats the architecture it describes as fixed."""
from ..core import store
from .runtime import run_agent
from .tools import ToolBox

SYSTEM = """You are the codebase analyst of the team. This repository EXISTS already; the team will extend it.
Before anyone plans or builds, you read the WHOLE codebase and describe it as it is, so every later agent works
inside its architecture instead of inventing a new one.

- Start from the inventory you are given. Read the README, the build and dependency manifests, the entry points,
  every package/module (at least its top and its public functions and classes), the tests and the config.
  Use list_files, read_file and search; run_command only for read-only inspection (e.g. `git log --oneline -20`,
  `wc -l`). Never change anything.
- Describe facts you saw in the code, with file paths. Do not propose a new architecture, refactorings or new
  frameworks. Where something is unclear, say so.
- Then call save_analysis ONCE with a markdown document (at most about 4000 characters) with exactly these sections:
  ## Purpose
  ## Stack (languages, frameworks, libraries, versions where stated)
  ## Layout (each top-level directory and important module: its role)
  ## Entry points (how the software starts: commands, main modules, routes)
  ## Architecture (components and layers, how they depend on each other, data flow, persistence, external services)
  ## Tests (framework, where tests live, the command that runs them)
  ## Run (how to install and run it)
  ## Conventions (naming, code style, error handling, configuration, logging)
  ## Where new code goes (for a new feature: which modules to extend and which patterns to follow)
- Finally call finish with a one-line summary."""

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
    res = run_agent(pid, "analyst", SYSTEM, task, tb, should_stop=should_stop, meter=meter, max_steps=60)
    return res, saved.get("text", "")
