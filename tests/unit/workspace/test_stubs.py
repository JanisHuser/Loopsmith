import pytest

from app.workspace import stubs

SCALE = '''from recipes.units import to_grams


class Scaler:
    """Scales."""

    @staticmethod
    def scale(grams: float, servings: int) -> float:
        """Scale the grams of 4 servings to `servings`.

        Calls: to_grams, missing_one
        """
        raise NotImplementedError

    def factor(self, servings: int) -> float:
        return servings / 4
'''
UNITS = '''def to_grams(amount: float, unit: str) -> float:
    """Convert to grams."""
    raise NotImplementedError("stub: recipes/units.py:to_grams")


def helper(x: int) -> int:
    return to_grams(x, "g") and Scaler.scale(1.0, x)
'''


@pytest.fixture
def ws(tmp_path):
    for rel, text in (("recipes/scale.py", SCALE), ("recipes/units.py", UNITS), ("tests/test_scale.py", "def t(): 1\n"),
                      (".loopsmith/acceptance/test_x.py", "def u(): 1\n"), ("recipes/broken.py", "def (:\n")):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    return tmp_path


def test_every_function_of_the_project_is_read_with_what_it_calls(ws):
    found = {f.name: f for f in stubs.read(ws)}
    assert set(found) == {"recipes/scale.py:Scaler.scale", "recipes/scale.py:Scaler.factor",
                          "recipes/units.py:to_grams", "recipes/units.py:helper"}  # no tests, no broken file
    scale = found["recipes/scale.py:Scaler.scale"]
    assert scale.empty and scale.calls == ("recipes/units.py:to_grams",) and scale.unknown == ("missing_one",)
    assert scale.signature.startswith("    @staticmethod\n    def scale(") and scale.signature.endswith('"""')
    assert (scale.first, scale.last) == (7, 13)
    assert not found["recipes/scale.py:Scaler.factor"].empty and found["recipes/units.py:to_grams"].empty
    assert found["recipes/units.py:helper"].calls == ("recipes/scale.py:Scaler.scale", "recipes/units.py:to_grams")


def test_the_signatures_of_a_system_are_listed_file_by_file(ws):
    text = stubs.signatures(stubs.read(ws))
    assert text.startswith("# recipes/scale.py\n    @staticmethod") and "# recipes/units.py\ndef to_grams(" in text
    assert "raise NotImplementedError" not in text and "return servings / 4" not in text


def test_a_body_goes_below_the_signature_and_the_docstring(ws):
    text = stubs.splice(SCALE, "Scaler.scale", "g = to_grams(grams, 'g')\nreturn g * servings / 4")
    assert "        g = to_grams(grams, 'g')\n        return g * servings / 4\n\n    def factor" in text
    assert "Calls: to_grams" in text and "NotImplementedError" not in text
    assert stubs.body_of(text, "Scaler.scale") == "g = to_grams(grams, 'g')\nreturn g * servings / 4"
    assert stubs.source(text, "Scaler.scale").startswith("    @staticmethod") and "factor" not in stubs.source(
        text, "Scaler.scale")
    back = stubs.emptied(text, "recipes/scale.py", "Scaler.scale")
    assert 'raise NotImplementedError("stub: recipes/scale.py:Scaler.scale")' in back
    with pytest.raises(ValueError, match="no function nope"):
        stubs.splice(SCALE, "nope", "pass")


def test_an_answer_gives_its_body_or_says_why_not():
    assert stubs.body_from("Here:\n```python\n    return a + b\n```", "add") == "return a + b"
    assert stubs.body_from("return a + b", "add") == "return a + b"
    whole = '```python\ndef add(a, b):\n    """Add."""\n    return a + b\n```'
    assert stubs.body_from(whole, "Calc.add") == "return a + b"
    for answer, why in (("```python\ndef add(a, b):\n    return a + b\n\ndef sub(a, b):\n    return a - b\n```",
                         "another function or class beside add"),
                        ("```python\nreturn a +\n```", "does not parse"), ("```python\n\n```", "holds no body")):
        with pytest.raises(ValueError, match=why):
            stubs.body_from(answer, "add")


def test_every_empty_body_names_its_stub_so_that_a_test_can_say_what_it_reached(ws):
    assert stubs.mark(ws, {"recipes/units.py:nothing"}) == []
    assert stubs.mark(ws) == ["recipes/scale.py"] and stubs.mark(ws) == []
    assert 'raise NotImplementedError("stub: recipes/scale.py:Scaler.scale")' in (ws / "recipes/scale.py").read_text()
    out = ('E   NotImplementedError: stub: recipes/units.py:to_grams\n'
           'E   NotImplementedError: stub: recipes/scale.py:Scaler.scale\nstub: recipes/units.py:to_grams')
    assert stubs.blocked_on(out, own="recipes/scale.py:Scaler.scale") == ["recipes/units.py:to_grams"]
    assert stubs.blocked_on("AssertionError: 299 != 300") == []


def test_the_imports_of_a_module_are_read_and_missing_ones_added_below_them():
    text = '"""A module."""\nimport re\nfrom typing import (\n    List,\n)\n\n\ndef f() -> None:\n    import os\n'
    assert stubs.imports(text) == ["import re", "from typing import (\n    List,\n)"]  # not the one inside f
    out = stubs.add_imports(text, ["from typing import Dict", "import re", "from typing import Dict"])
    assert out.split("\n")[5] == "from typing import Dict" and out.count("import re") == 1
    assert out.count("from typing import Dict") == 1 and stubs.add_imports(out, ["import re"]) == out
    bare = stubs.add_imports("def f() -> None:\n    pass\n", ["import math"])
    assert bare == "import math\n\ndef f() -> None:\n    pass\n"
    doc = stubs.add_imports('"""Doc."""\n\nX = 1\n', ["import math"])
    assert doc == '"""Doc."""\nimport math\n\nX = 1\n'
    assert stubs.add_imports("def broken(:\n", ["import math"]) == "def broken(:\n" and stubs.imports("def (:") == []


def test_an_empty_body_is_read_with_what_it_says(tmp_path):
    (tmp_path / "svc.py").write_text(
        'def a() -> int:\n    """A."""\n    raise NotImplementedError("not implemented yet (F1)")\n\n\n'
        'def b() -> int:\n    raise NotImplementedError\n\n\n'
        'def c() -> int:\n    raise ValueError("not implemented yet (F1)")\n')
    says = {f.symbol: (f.empty, f.says) for f in stubs.read(tmp_path)}
    assert says == {"a": (True, "not implemented yet (F1)"), "b": (True, ""), "c": (False, "")}
    assert [f.says for f in stubs.read_file((tmp_path / "svc.py").read_text(), "svc.py")] == [
        "not implemented yet (F1)", "", ""]



CONTRACTED = '''def to_grams(x: float) -> float:
    """Grams."""
    raise NotImplementedError


# what it is for
# @serves cook/scale-a-recipe
# @calls to_grams
# @refuses ValueError when servings is below 1
@route("/scale")
def scale(x: float, servings: int) -> float:
    """Scale.

    Calls: nothing_of_the_kind
    """
    raise NotImplementedError
'''


def test_contract_lines_belong_to_the_signature_and_say_what_a_stub_calls(tmp_path):
    (tmp_path / "mod.py").write_text(CONTRACTED)
    grams, scale = stubs.read(tmp_path)
    assert not grams.contract and grams.signature.startswith("def to_grams")
    assert scale.signature.startswith("# what it is for\n# @serves cook/scale-a-recipe") and scale.first == 6
    assert scale.calls == ("mod.py:to_grams",) and scale.unknown == ()  # the lines, not the docstring's `Calls:`
    assert scale.contract.serves == ("cook/scale-a-recipe",) and scale.contract.refused() == {"ValueError"}
    assert scale.docstring_calls and not grams.docstring_calls
    assert stubs.source(CONTRACTED, "scale").startswith("# what it is for")
    assert stubs.read_file(CONTRACTED, "mod.py")[1].signature == scale.signature
    filled = stubs.splice(CONTRACTED, "scale", "return to_grams(x) * servings")
    assert "# @refuses ValueError when servings is below 1\n@route" in filled  # a body leaves the lines alone


def test_what_is_no_contract_line_is_named_with_its_place(tmp_path):
    (tmp_path / "mod.py").write_text("# @calls lost\n\n# @returns x\n# @refuses ValueError\ndef f() -> None:\n"
                                     "    raise NotImplementedError\n")
    lost, when, tag = sorted(stubs.contract_problems(tmp_path), key=lambda x: ("line 1" not in x, x))
    assert lost.startswith("mod.py line 1: `# @calls lost` belongs to no function: what follows it is `def f() -> "
                           "None:`") and "above its decorators" in lost and "never the first line of a file" in lost
    assert tag.startswith("mod.py:f: `@returns` is no contract line") and "does not say when" in when
    (tmp_path / "mod.py").write_text(CONTRACTED)
    assert stubs.contract_problems(tmp_path) == []


def test_a_contract_line_above_the_block_that_runs_the_program_is_told_to_make_a_function(tmp_path):
    (tmp_path / "calc.py").write_text("import sys\n\n# @serves add/print-a-sum\n# @calls add\n"
                                      "if __name__ == \"__main__\":\n    print(sys.argv)\n")
    serves, calls = stubs.contract_problems(tmp_path)
    assert serves.startswith("calc.py line 3: `# @serves add/print-a-sum` belongs to no function: what follows it "
                             "is `if __name__ == \"__main__\":`. It stands above the block that runs the program")
    assert "into a function of its own" in serves and "one line that calls it" in calls
