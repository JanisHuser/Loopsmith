"""What watches a body while its tests run: one folder per language. A language's folder holds what Loopsmith needs
to bring its watcher to the sandbox (`wrap`: a test command with the watcher around it) and the watcher itself, which
runs INSIDE the sandbox beside the project's code: it imports nothing of Loopsmith and only reports, in the one shape
contractwatch.py judges:

    {"calls": [[caller, callee], ...],
     "left": [{"by": name, "what": "KeyError", "bases": [...], "status": 404 | null, "line": 12, "says": "..."}]}

A new language is a folder here with SUFFIXES and wrap, listed in ALL.
"""
from types import ModuleType

from . import python

ALL: tuple[ModuleType, ...] = (python,)


def for_file(file: str) -> ModuleType | None:
    """The watcher of the language this file is written in, None when there is none yet."""
    return next((w for w in ALL if file.endswith(w.SUFFIXES)), None)
