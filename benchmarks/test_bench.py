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


def test_a_function_is_replaced_by_its_name_and_new_code_goes_next_to_one(tmp_path: Path):
    ws = bench.Workspace(bench.CASES / "02_add_methods", tmp_path / "repo")
    said, kind = ws.insert_code("inventory.py", "def total_value(self) -> float:\n    return round(sum(i.quantity * "
                                "i.price for i in self._items.values()), 2)", after="Inventory.get")
    assert (said, kind) == ("inserted into inventory.py, after Inventory.get", "")
    said, kind = ws.insert_code("inventory.py", "    def low_stock(self, threshold: int) -> list[str]:\n        return "
                                "sorted(i.name for i in self._items.values() if i.quantity < threshold)",
                                before="Inventory.add")
    assert kind == "" and ws.accepted()[0]
    said, kind = ws.replace_symbol("inventory.py", "Inventory.get", "def get(self, name):\n    return None")
    assert kind == "" and "        return None" in (ws.root / "inventory.py").read_text()
    assert ws.replace_symbol("inventory.py", "Inventory.nope", "x = 1") == (
        "error: inventory.py has no Inventory.nope. It has: Item, Inventory, Inventory.__init__, Inventory.low_stock, "
        "Inventory.add, Inventory.remove, Inventory.get, Inventory.total_value.", "no_symbol")


def test_code_that_does_not_parse_is_not_written_and_an_assignment_has_a_name_too(tmp_path: Path):
    ws = bench.Workspace(bench.CASES / "07_route_order", tmp_path / "repo")
    before = (ws.root / "app.py").read_text()
    said, kind = ws.replace_symbol("app.py", "health", "def health(:\n    return 200")
    assert kind == "syntax" and "would no longer parse (line 34" in said and (ws.root / "app.py").read_text() == before
    route = ('@app.get("/items/export")\ndef export_items():\n    rows = [f"{i[\'id\']},{i[\'name\']},{i[\'grams\']}" '
             'for _, i in sorted(ITEMS.items())]\n    return 200, "\\n".join(["id,name,grams", *rows])')
    assert ws.insert_code("app.py", route, before="get_item")[1] == "" and ws.accepted()[0]
    assert ws.replace_symbol("app.py", "ITEMS", "ITEMS = {}")[1] == ""
    assert ws.insert_code("app.py", "import os", before="TOP")[1] == ""
    assert (ws.root / "app.py").read_text().startswith("import os\n")


def test_changes_written_as_plain_text_with_fenced_code_are_made():
    case = bench.CASES / "07_route_order"
    route = ("INSERT BEFORE get_item IN app.py\n```python\n@app.get(\"/items/export\")\ndef export_items():\n"
             "    rows = [f\"{i['id']},{i['name']},{i['grams']}\" for _, i in sorted(ITEMS.items())]\n"
             "    return 200, \"\\n\".join([\"id,name,grams\", *rows])\n```")
    answers = [route, "REPLACE nothing IN app.py\n```\nx = 1\n```"]

    def ask(messages: list, tools: list) -> dict:
        assert "write_file" not in {t["function"]["name"] for t in tools} and "INSERT AFTER" in messages[0]["content"]
        if answers:
            return {"choices": [{"message": {"content": answers.pop(0)}}], "usage": {}}
        return scripted()(messages, tools)

    rec = bench.trial(case, ask, edit="fenced", keep=True)
    assert rec["accepted"] and rec["trace"] == ["INSERT_BEFORE", "REPLACE!no_symbol", "finish"]
    assert rec["messages"][3]["content"] == "inserted into app.py, before get_item"
    assert rec["errors"] == {"no_symbol": 1} and rec["used"]["INSERT_BEFORE"] == 1


def test_a_whole_file_written_as_plain_text(tmp_path: Path):
    ws = bench.Workspace(CASE, tmp_path / "repo")
    assert ws.fenced("I add a file.\n\n**FILE: `notes/a.py`**\n```python\nX = 1\n```\ndone") == [
        ("FILE", "wrote notes/a.py (1 lines)", "")]
    assert (ws.root / "notes/a.py").read_text() == "X = 1\n"
    assert ws.fenced("REPLACE slugify\n```\nx\n```")[0][2] == "bad_format"


def test_the_line_that_says_where_may_be_the_first_of_the_block_and_a_block_without_one_is_refused(tmp_path: Path):
    ws = bench.Workspace(CASE, tmp_path / "repo")
    fixed = ('Here it is:\n\n```python\nREPLACE slugify IN textutil.py\ndef slugify(text: str) -> str:\n'
             '    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")\n```\n')
    assert ws.fenced(fixed) == [("REPLACE", "replaced slugify in textutil.py", "")]
    assert ws.accepted()[0]
    assert ws.fenced("```python\nx = 1\n```") == [("CODE", bench.NO_HEAD, "bad_format")]
    assert ws.fenced("no code here") == []


def test_changes_of_an_answer_are_made_before_its_tool_calls_run():
    fixed = (CASE / "solution" / "textutil.py").read_text()

    def ask(messages: list, tools: list) -> dict:
        if len(messages) > 2:
            return scripted()(messages, tools)
        answer = scripted(("run_tests", {}))(messages, tools)
        answer["choices"][0]["message"]["content"] = f"FILE: textutil.py\n```python\n{fixed}```"
        return answer

    rec = bench.trial(CASE, ask, edit="fenced", keep=True)
    assert rec["accepted"] and rec["trace"] == ["FILE", "run_tests", "finish"]
    assert rec["messages"][3]["content"].startswith("exit code: 0") and rec["messages"][4]["content"].startswith("wrote")


# ---------------------------------------------------------------- the leaf builder without an agent

def answers(*texts: str):
    """A model that gives these answers in turn, as plain text, and what it was asked."""
    left, seen = list(texts), []

    def ask(messages: list, tools: list) -> dict:
        seen.append((list(messages), tools))
        return {"choices": [{"message": {"content": left.pop(0)}}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 5}}
    return ask, seen


GOOD = '```python\ntext = re.sub(r"[^a-z0-9]+", "-", text.lower())\nreturn text.strip("-")\n```'


def test_a_stub_is_filled_in_one_call_without_tools():
    ask, seen = answers(GOOD)
    rec = bench.fill(CASE, ask)
    assert rec["accepted"] and (rec["stubs"], rec["filled"], rec["filled_first"], rec["calls"]) == (1, 1, 1, 1)
    assert rec["trace"] == ["slugify@1"] and rec["end"] == "filled" and rec["edit"] == "body"
    assert rec["brief"] == "stub, 2 calls, retry same"
    messages, tools = seen[0]
    assert tools == [] and messages[0]["content"] == bench.BODY_SKILL
    assert "raise NotImplementedError" in messages[1]["content"] and "def test_slugify_edges" in messages[1]["content"]
    assert messages[1]["content"].endswith("Write the body of `slugify`.")


def test_a_body_that_fails_its_tests_gets_one_more_call_with_the_gates_output():
    ask, seen = answers('```python\nreturn text.lower()\n```', GOOD)
    rec = bench.fill(CASE, ask, keep=True)
    assert rec["accepted"] and rec["filled_first"] == 0 and rec["trace"] == ["slugify@2"] and rec["errors"] == {"gate": 1}
    again = seen[1][0][-1]["content"]
    assert again.startswith("That body did not pass:") and "test_slugify" in again
    assert [len(m) for m in rec["messages"]] == [3, 5]


def test_a_stub_is_left_empty_after_two_failed_calls():
    rec = bench.fill(CASE, answers("```python\nreturn text\n```", "I am not sure.\n```python\nreturn (\n```")[0])
    assert not rec["accepted"] and rec["filled"] == 0 and rec["end"] == "not filled"
    assert rec["errors"] == {"gate": 1, "refused": 1} and rec["calls"] == 2


def test_an_answer_with_its_signature_gives_its_body_and_a_second_function_is_refused():
    with_signature = ('def slugify(text: str) -> str:\n    """Doc."""\n    def clean(t):\n        return t.strip("-")\n'
                      '    return clean(text)\n')
    assert bench.body_from(with_signature, "slugify") == 'def clean(t):\n    return t.strip("-")\nreturn clean(text)'
    assert bench.body_from("    return 1\n", "Inventory.total_value") == "return 1"
    for bad, why in (("def slugify(text):\n    return text\n\ndef helper():\n    return 1\n", "another function"),
                     ('def slugify(text):\n    """Only this."""\n', "no body"), ("```python\n\n```", "no code"),
                     ("return (", "does not parse (its line 1")):
        try:
            bench.body_from(bad, "slugify")
        except ValueError as e:
            assert why in str(e)
        else:
            raise AssertionError(bad)


def test_a_body_goes_in_below_the_docstring_at_the_methods_indentation():
    stub = (bench.CASES / "02_add_methods" / "stubs" / "inventory.py").read_text()
    out = bench.splice(stub, "Inventory.total_value", "total = 0.0\nreturn total")
    assert ('        """The sum of quantity * price over all items, rounded to 2 decimals."""\n        total = 0.0\n'
            "        return total\n\n    def low_stock") in out
    assert out.count("raise NotImplementedError") == 1 and bench.body_of(out, "Inventory.total_value") == (
        "total = 0.0\nreturn total")


def test_the_summary_counts_stubs_filled_per_minute():
    rows = [bench.fill(CASE, answers(GOOD)[0]) | {"model": "m", "think": "off", "seconds": 30.0} for _ in range(2)]
    (s,) = bench.summarize(rows)
    assert (s["stubs_filled"], s["first_call"], s["stubs_per_minute"], s["acceptance"]) == ("2/2", "2/2", 2.0, 1.0)


def test_a_retry_can_ask_for_the_reason_first_and_go_to_another_caller():
    first, seen = answers("```python\nreturn text\n```")
    second, seen_again = answers("```python\nreturn text\n```", f"It never strips the dashes.\n```python\nreturn text\n```\n"
                                 f"A body that does:\n{GOOD}")
    rec = bench.fill(CASE, first, retry="diagnose", tries=3, again=second)
    assert rec["accepted"] and rec["trace"] == ["slugify@3"] and rec["brief"] == "stub, 3 calls, retry diagnose"
    assert len(seen) == 1 and len(seen_again) == 2
    assert seen_again[0][0][-1]["content"].endswith(bench.AGAIN["diagnose"])


def test_a_failed_body_can_be_shown_in_a_conversation_of_its_own_and_the_first_call_can_plan():
    ask, seen = answers("slugify('A  b') must return 'a-b'\n```python\nreturn text\n```", GOOD)
    rec = bench.fill(CASE, ask, retry="fresh", plan="tests")
    assert rec["accepted"] and rec["trace"] == ["slugify@2"]
    assert rec["brief"] == "stub, 2 calls, retry fresh, plan tests"
    assert seen[0][0][1]["content"].endswith(bench.PLAN)
    again = seen[1][0]
    assert len(again) == 2 and "did NOT pass. Do not send it again:\n```python\nreturn text\n```" in again[1]["content"]
    assert bench.PLAN not in again[1]["content"] and "test_slugify" in again[1]["content"]


def test_after_a_failed_first_call_several_bodies_are_asked_for_and_the_first_that_passes_is_taken():
    ask, seen = answers("```python\nreturn text\n```", "```python\nreturn text.lower()\n```", GOOD)
    rec = bench.fill(CASE, ask, retry="diagnose", samples=3)
    assert rec["accepted"] and rec["trace"] == ["slugify@2"] and rec["calls"] == 3 and rec["errors"] == {"gate": 2}
    assert seen[1][0] == seen[2][0] and rec["brief"].endswith("3 samples")


def test_a_failed_body_is_turned_into_advice_and_the_next_call_never_sees_the_old_body():
    ask, seen = answers("```python\nreturn text.upper()\n```", "It must lower-case 'Hello' and join words with one dash."
                        "\n```python\nreturn text.upper()\n```", GOOD)
    rec = bench.fill(CASE, ask, retry="advice")
    assert rec["accepted"] and rec["trace"] == ["slugify@2"] and rec["calls"] == 3
    why, final = seen[1][0], seen[2][0]
    assert why[-1]["content"].startswith("That body did not pass:") and "No code now." in why[-1]["content"]
    assert len(final) == 2 and "text.upper()" not in final[1]["content"]
    assert "What it got wrong, and what yours must do:\nIt must lower-case 'Hello' and join words with one dash." in (
        final[1]["content"])


def test_the_ladder_corrects_first_and_gives_advice_when_a_body_comes_back_unchanged():
    wrong = "```python\nreturn text.upper()\n```"
    ask, seen = answers(wrong, wrong, "Lower-case it and join the words with one dash.", GOOD)
    rec = bench.fill(CASE, ask, retry="ladder", tries=3, plan="rules", full=True, focus=True)
    assert rec["accepted"] and rec["trace"] == ["slugify@3"] and rec["errors"] == {"gate": 1, "repeated": 1}
    assert rec["brief"] == "stub, 3 calls, retry ladder, plan rules, full output, focus"
    first, second, why, third = (m for m, _ in seen)
    assert first[1]["content"].endswith(bench.RULES)
    assert "THE FUNCTION TO WRITE:\n```python\ndef slugify(text: str) -> str:" in first[1]["content"]
    assert second[-1]["content"].endswith(bench.AGAIN["diagnose"]) and "No code now." in why[-1]["content"]
    assert len(third) == 2 and "Lower-case it and join the words with one dash." in third[1]["content"]
    assert bench.RULES not in third[1]["content"]


def test_the_gates_output_in_full_shows_both_sides_of_a_comparison(tmp_path: Path):
    ws = bench.Workspace(bench.CASES / "07_route_order", tmp_path / "repo", stubs=True)
    path = ws.root / "app.py"
    path.write_text(bench.splice(path.read_text(), "export_items", 'return 200, "id,name,grams\\n" + "".join('
                                 'f"{i[\'id\']},{i[\'name\']},{i[\'grams\']}\\n" for _, i in sorted(ITEMS.items()))'))
    short = bench.run_pytest(ws.root, "tests/test_app.py")[1]
    full = bench.run_pytest(ws.root, "tests/test_app.py", full=True)[1]
    assert "'id,name,gram...\\n3,salt,20\\n'" in short and "1,flour,500\\n2,sugar,250\\n3,salt,20\\n' ==" not in short
    assert "1,flour,500\\n2,sugar,250\\n3,salt,20\\n' == 'id,name,grams\\n1,flour,500\\n2,sugar,250\\n3,salt,20'" in full
