"""What a run may write: one rule per kind of access (ToolBox mode), no LLM. A rule gets the workspace-relative path and
returns "" or the refusal, which names what the run can do instead. A new kind of run is a new line in RULES, not a
branch in ToolBox. What a saved file must look like is in FORMATS (malformed): requirement, story and system files.

  builder       everything but .loopsmith/ and the requirement and system files
  verifier      locked tests only (.loopsmith/acceptance/)
  reviewer      nothing
  merger        the files ToolBox(writable=...) names
  architect     system files only (docs/architecture/<system>.md)
  requirements  requirement and story files only (docs/requirements/<story>/<name>.md)
  designer      stubs: code, but no tests, no requirement or system files, nothing in .loopsmith/
"""
from collections.abc import Callable

from pathlib import Path

from ..project import requirement_files, system_files
from ..workspace import testfiles
from ..workspace.shell import PROTECTED

ACCEPTANCE = PROTECTED + "/acceptance"
REQUIREMENTS = requirement_files.ROOT
ARCHITECTURE = system_files.ROOT
PLAN_HINT = (" If a command of the plan is wrong (setup, test, start, ready, smoke), load the skill `run-commands` and "
             "correct it with set_run_commands.")
# What a worker on one stub is told when it writes outside the stub's file (ToolBox.outside).
STUB_HINT = (" You change the body of your stub and nothing else. If the stub cannot be filled as it is, load the "
             "skill `disputed-signature` (its signature is wrong) or `disputed-test` (its test is wrong).")


def under(rel: str, folder: str) -> bool:
    return rel == folder or rel.startswith(folder + "/")


def _builder(rel: str) -> str:
    if under(rel, ACCEPTANCE):
        return f"{rel} is a locked acceptance file. If a check is wrong, use dispute_check."
    if under(rel, PROTECTED):
        return f"{rel} is only Loopsmith's copy: changing it changes nothing.{PLAN_HINT}"
    if under(rel, REQUIREMENTS) or under(rel, ARCHITECTURE):
        return (f"not allowed: {rel}. Requirements and system files change only with the user: build what they say. "
                f"What you write yourself (code, tests, a README) goes into a file of its own outside "
                f"{REQUIREMENTS}/ and {ARCHITECTURE}/: send the same content with that path. Only if a requirement "
                f"cannot be built as it is written, say which and why: with ask_clarification on a ticket, in your "
                f"answer in a chat.")
    return ""


def _verifier(rel: str) -> str:
    if rel.startswith(ACCEPTANCE + "/"):
        return ""
    return (f"not allowed: {rel}. You write ONLY acceptance tests, never implementation code. The implementation "
            f"is SUPPOSED to be missing now; the builder creates it later to make your tests pass. Write your "
            f"test under {ACCEPTANCE}/, run it once (failing is expected), then call register_check.")


def _architect(rel: str) -> str:
    if rel.startswith(ARCHITECTURE + "/") and rel.endswith(".md") and rel.count("/") == 2:
        return ""
    return (f"not allowed: {rel}. You write ONLY system files: {ARCHITECTURE}/<system>.md, one per system. Code is "
            f"written later, from the files the user agreed.")


def _requirements(rel: str) -> str:
    if rel.startswith(REQUIREMENTS + "/") and rel.endswith(".md") and rel.count("/") == 3:
        return ""
    return (f"not allowed: {rel}. You write ONLY requirement and story files: {REQUIREMENTS}/<story>/<name>.md and "
            f"{REQUIREMENTS}/<story>/story.md. A requirement without a story: ask the user which story it belongs to.")


def _designer(rel: str) -> str:
    if under(rel, PROTECTED) or testfiles.is_test_file(rel):
        return (f"not allowed: {rel}. You write ONLY stubs: files, classes and typed signatures with empty bodies. "
                f"Tests are written by the Verifier, against your stubs.")
    if under(rel, REQUIREMENTS) or under(rel, ARCHITECTURE):
        return (f"not allowed: {rel}. You write ONLY stubs. Requirements and system files change only with the user: "
                f"say in finish what does not fit, and design what fits.")
    return ""


RULES: dict[str, Callable[[str], str]] = {
    "builder": _builder, "verifier": _verifier, "reviewer": lambda rel: "reviewer is read-only",
    "merger": lambda rel: "", "architect": _architect, "requirements": _requirements, "designer": _designer}


def refusal(mode: str, rel: str) -> str:
    """Why a run with this access may not write `rel`, "" when it may."""
    return RULES[mode](rel)


# What a file must look like to be saved, per kind of access: (workspace, path, the text to save) -> "" or the refusal.
FORMATS: dict[str, Callable[[Path, str, str], str]] = {"requirements": requirement_files.refusal,
                                                        "architect": system_files.refusal}


def malformed(mode: str, root: Path, rel: str, text: str) -> str:
    """Why a run with this access may not save `rel` with this text, "" when it may: the format of the files it
    writes, checked at every save."""
    check = FORMATS.get(mode)
    return check(root, rel, text) if check else ""


# What a run may delete with delete_file, per kind of access: (workspace, path) -> "" or the refusal. The authors
# only: a rename is the new file and the old one gone, and every other run that deletes has a shell.
DELETES: dict[str, Callable[[Path, str], str]] = {"requirements": requirement_files.kept,
                                                  "architect": system_files.kept}


def undeletable(mode: str, root: Path, rel: str) -> str:
    """Why a run with this access may not delete the file `rel`, "" when it may."""
    check = DELETES.get(mode)
    return check(root, rel) if check else f"not deleted: this run deletes no files. Change {rel} with edit_file."

