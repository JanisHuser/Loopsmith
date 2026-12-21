"""The benchmark runner itself, with a scripted model: no model server."""
import argparse
import json
from pathlib import Path

import bench

CASE = bench.CASES / "01_fix_bug"


def scripted(*calls: tuple[str, dict]):
    """A model that makes these tool calls in turn, then only calls finish."""
    left = list(calls)

    def ask(messages: list, tools: list) -> dict:
        name, args = left.pop(0) if left else ("finish", {"summary": "done"})
        return {"choices": [{"message": {"content": "", "tool_calls": [
            {"id": "c1", "function": {"name": name, "arguments": json.dumps(args)}}]}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 10}}
    return ask


def test_every_case_fails_as_it_is_and_passes_with_its_solution():
    assert bench.cmd_selftest(argparse.Namespace()) == 0


def test_a_trial_is_accepted_when_the_hidden_check_passes():
    fixed = (CASE / "solution" / "textutil.py").read_text()
    rec = bench.trial(CASE, scripted(("read_file", {"path": "textutil.py"}),
                                     ("write_file", {"path": "textutil.py", "content": fixed})))
    assert rec["accepted"] and rec["finished"] and rec["end"] == "finish"
    assert rec["steps"] == 3 and rec["errors"] == {} and rec["first_prompt"] == 100


def test_finish_is_refused_while_the_tests_fail_and_the_trial_is_not_accepted():
    rec = bench.trial(CASE, scripted())
    assert not rec["accepted"] and not rec["finished"]
    assert rec["end"] == "finish refused 3 times" and rec["errors"] == {"refused": 3}


def test_without_the_gate_a_finish_ends_the_trial_and_the_check_still_decides():
    rec = bench.trial(CASE, scripted(), gate=False)
    assert rec["finished"] and not rec["accepted"]


def test_errors_are_counted_by_kind_and_the_loopsmith_tools_answer():
    rec = bench.trial(CASE, scripted(("edit_file", {"path": "textutil.py", "old": "nothing like it", "new": "x"}),
                                     ("edit_file", {"path": "nope.py", "old": "a", "new": "b"}),
                                     ("write_playbook", {}), ("use_skill", {"name": "debugging"}),
                                     ("search", {"pattern": "def slugify"})),
                      tools_kind="loopsmith", brief="loopsmith", max_steps=6)
    assert rec["errors"] == {"edit_miss": 1, "no_file": 1, "unknown_tool": 1, "refused": 1}
    assert rec["off_task"] == 1 and rec["edit"] == "loopsmith" and rec["end"] == "steps"


def test_replace_lines_changes_the_lines_read_file_numbers(tmp_path: Path):
    ws = bench.Workspace(CASE, tmp_path / "repo")
    shown, _ = ws.read_file("textutil.py", 7, 7)
    assert shown.startswith("   7| ") and "re.sub" in shown
    said, kind = ws.replace_lines("textutil.py", 7, 8, '    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")')
    assert kind == "" and "lines 7-8 replaced" in said
    assert ws.accepted()[0]
    assert ws.replace_lines("textutil.py", 90, 91, "x")[1] == "bad_lines"


def test_a_path_outside_the_workspace_is_refused(tmp_path: Path):
    ws = bench.Workspace(CASE, tmp_path / "repo")
    assert ws.read_file("../../etc/passwd")[1] == "no_file"
    assert ws.write_file("../x.py", "1")[1] == "bad_path"


def test_summary_counts_acceptance_and_accepted_per_minute():
    rows = [{"model": "m", "think": "off", "brief": "short", "tools": "min", "edit": "old_new", "case": "a",
             "accepted": ok, "seconds": 30, "tool_calls": 10, "errors": {"edit_miss": 2}, "steps": 5, "off_task": 1,
             "completion": 100, "llm_seconds": 10, "first_prompt": 300, "finished": ok} for ok in (True, False)]
    (s,) = bench.summarize(rows)
    assert (s["trials"], s["accepted"], s["acceptance"], s["accepted_per_minute"]) == (2, 1, 0.5, 1.0)
    assert s["errors_per_100_calls"] == 20.0 and s["off_task_per_100_calls"] == 10.0 and s["by_case"] == {"a": "1/2"}
