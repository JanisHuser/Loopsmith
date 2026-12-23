from app.agents import base
from app.agents.designer import Designer
from app.core import store


def test_the_task_holds_the_system_the_story_and_its_requirements(recipes):
    text = Designer(recipes, "recipe-api", "cook").task()
    assert "THE SYSTEM (recipe-api)" in text and "## Stack\nPython" in text
    assert "--- docs/requirements/cook/story.md" in text and "- 4 → 6: 300 g" in text and "recipes/" in text


def test_the_task_holds_the_plan_when_no_system_file_exists_and_what_the_user_decided(recipes):
    from app.core import store
    store.mutate(recipes, lambda p: p.update(notes=["Write in German"], clarifications=[
        {"id": "CLR-1", "status": "answered", "question": "Which unit?", "answer": "always grams"}]))
    text = Designer(recipes, "recipes", "cook", plan="Stack: Python\nCONTRACT:\nscale(recipe)").task()
    assert "THE SYSTEM (recipes):\nStack: Python" in text and "- Write in German" in text
    assert "- Which unit? → always grams" in text


def test_it_writes_stubs_and_nothing_else(recipes, monkeypatch):
    def agent(pid, role, system, task, tb, **kw):
        assert role == "designer:recipe-api" and "SKILL: design-stubs" in system
        assert tb.execute("write_file", {"path": "recipes/units.py", "content": "x = 1\n"})[0].startswith("wrote")
        assert "Verifier" in tb.execute("write_file", {"path": "tests/test_units.py", "content": "x\n"})[0]
        assert "error" in tb.execute("write_file", {"path": "docs/requirements/cook/new.md", "content": "x\n"})[0]
        path = tb.root / "recipes/scale.py"
        path.write_text(path.read_text().replace("def scale(", "# @serves cook/scale-a-recipe\ndef scale("))
        return {"ok": True, "result": "added units"}

    monkeypatch.setattr(base, "run_agent", agent)
    assert Designer(recipes, "recipe-api", "cook").design() == {
        "links": {"recipes/scale.py:scale": ["cook/scale-a-recipe"]}, "summary": "added units"}


def test_a_disputed_signature_is_answered_in_a_run_of_its_own(recipes, monkeypatch):
    seen = []
    monkeypatch.setattr(base, "run_agent", lambda pid, role, system, task, tb, **kw: seen.append(task) or {
        "ok": True, "result": "kept: servings is all it needs"})
    d = Designer(recipes, "recipe-api", "cook")
    assert d.review_dispute("recipes/scale.py:scale", "it needs the unit") == "kept: servings is all it needs"
    assert "disputes its signature" in seen[0] and "it needs the unit" in seen[0]


BODY = ("def convert(grams: float, unit: str) -> float:\n    \"\"\"Convert grams to a unit.\"\"\"\n"
        "    table = {'kg': 1000.0, 'g': 1.0}\n    if unit not in table:\n        raise ValueError(unit)\n"
        "    factor = table[unit]\n    result = grams / factor\n    rounded = round(result, 3)\n    return rounded\n")
ROUTE = ("def api_scale(grams: float, servings: int) -> float:\n    \"\"\"The endpoint.\"\"\"\n"
         "    return scale(grams, servings)\n")


def test_finish_is_refused_while_the_design_is_no_contract(recipes):
    d = Designer(recipes, "recipe-api", "cook", needs=["cook/scale-a-recipe"])
    tb, ws = d.toolbox, d.workspace()
    (ws / "recipes/units.py").write_text(BODY)  # a function it added, implemented
    (ws / "recipes/api.py").write_text("from recipes.scale import scale\n\n\n" + ROUTE)  # wiring: its to write
    refused = tb.execute("finish", {"summary": "done"})[0]
    assert refused.startswith("error: finish refused, the design is not a contract yet")
    assert "Done for you, nothing to correct there:\n- recipes/units.py:convert had a body of 7 line(s)" in refused
    emptied = (ws / "recipes/units.py").read_text()  # the gate took the body out itself: no model is asked for that
    assert 'raise NotImplementedError("stub: recipes/units.py:convert")' in emptied and "table" not in emptied
    assert "has no entry point: write the contract line `# @serves cook/scale-a-recipe` directly above" in refused
    assert "The functions there are, each by its first line:" in refused
    assert "recipes/api.py: `def api_scale(grams: float, servings: int) -> float:`" in refused
    assert d.bodies() == {} and d.made == {"recipes/units.py:convert"}
    served = "# @serves cook/scale-a-recipe\n" + ROUTE
    (ws / "recipes/api.py").write_text("from recipes.scale import scale\n\n\n" + served)
    assert tb.execute("finish", {"summary": "a contract"})[0] == "a contract" and d.bodies() == {}


def test_a_body_that_was_there_before_the_run_stays(recipes):
    ws = Designer(recipes, "recipe-api", "cook").workspace()
    (ws / "recipes/units.py").write_text(BODY)
    d = Designer(recipes, "recipe-api", "cook")
    (ws / "recipes/scale.py").write_text((ws / "recipes/scale.py").read_text().replace(
        "    raise NotImplementedError\n", "    a = grams\n    b = servings\n    c = a * b\n    d = c / 4\n"
        "    e = round(d, 1)\n    return e\n"))
    assert d.toolbox and d.bodies() == {}  # the snapshot is taken with the toolbox: before the run's first step
    d2 = Designer(recipes, "recipe-api", "cook")
    assert d2.toolbox
    (ws / "recipes/units.py").write_text(BODY.replace("rounded = round(result, 3)", "rounded = round(result, 2)"))
    assert d2.bodies() == {}  # code that was there, changed: not a stub it left filled


def test_a_body_written_into_what_was_only_wiring_is_refused(recipes):
    ws = Designer(recipes, "recipe-api", "cook").workspace()
    (ws / "recipes/units.py").write_text(BODY.split("    table")[0] + "    pass\n")  # a skeleton's function
    d = Designer(recipes, "recipe-api", "cook")
    assert d.toolbox and d.bodies() == {}
    (ws / "recipes/units.py").write_text(BODY)
    assert d.bodies() == {"recipes/units.py:convert": 7}


def test_a_stub_without_types_is_refused(recipes):
    ws = Designer(recipes, "recipe-api", "cook").workspace()
    (ws / "recipes/cli.py").write_text('def main():\n    """Run it."""\n    raise NotImplementedError\n')  # skeleton
    d = Designer(recipes, "recipe-api", "cook", needs=["cook/scale-a-recipe"])
    assert d.toolbox and d.untyped() == []  # not this run's
    (ws / "recipes/cli.py").write_text('# @serves cook/scale-a-recipe\ndef main():\n    """Run it."""\n'
                                       "    raise NotImplementedError\n")
    (ws / "recipes/units.py").write_text('def to(grams, unit: str) -> float:\n    """Convert."""\n'
                                         "    raise NotImplementedError\n")
    refused = d.toolbox.execute("finish", {"summary": "done"})[0]
    assert "recipes/cli.py:main has no type for what it returns" in refused
    assert "recipes/units.py:to has no type for the parameter grams." in refused
    typed = (ws / "recipes/cli.py").read_text().replace("def main():", "def main(argv: list[str]) -> int:")
    (ws / "recipes/cli.py").write_text(typed)
    assert [x.split(" has no type")[0] for x in d.untyped()] == ["recipes/units.py:to"]
    (ws / "recipes/units.py").write_text('def to(grams, unit: str) -> float:\n    """To."""\n    return grams * 2\n')
    assert d.bodies() == {"recipes/units.py:to": 1}
    refused = d.toolbox.execute("finish", {"summary": "done"})[0]  # emptied, and asked for its types in one refusal
    assert "recipes/units.py:to had a body of 1 line(s)" in refused
    assert "recipes/units.py:to has no type for the parameter grams." in refused


def test_a_short_body_that_calls_nothing_of_the_project_is_code(recipes):
    d = Designer(recipes, "recipe-api", "cook")
    ws = d.workspace()
    assert d.toolbox
    (ws / "recipes/units.py").write_text('def add(a: int, b: int) -> int:\n    """The sum."""\n    return a + b\n')
    (ws / "recipes/api.py").write_text("from recipes.scale import scale\n\n\n" + ROUTE)
    assert d.bodies() == {"recipes/units.py:add": 1}  # the route passes on to scale: wiring


SERVICE = ('def store_recipe(name: str) -> int:\n    """Store it."""\n'
           '    raise NotImplementedError("not implemented yet (F1)")\n\n\n'
           'def plan_week(day: str) -> int:\n    raise NotImplementedError("not implemented yet (F2)")\n')
ENTRY = ('# @serves cook/scale-a-recipe\ndef api_store(name: str) -> int:\n    """The endpoint."""\n'
         '    raise NotImplementedError\n')


def test_finish_is_refused_while_a_function_of_the_story_is_reached_from_no_entry_point(recipes):
    """The endpoints were stubs, the service functions behind them stayed the skeleton's placeholders: only a stub
    gets a body, so no endpoint could pass a test."""
    d = Designer(recipes, "recipe-api", "cook", feature="F1")
    tb, ws = d.toolbox, d.workspace()
    (ws / "recipes/service.py").write_text(SERVICE)
    (ws / "recipes/api.py").write_text(ENTRY)
    refused = tb.execute("finish", {"summary": "done"})[0]
    assert refused.startswith("error: finish refused, the design is not a contract yet")
    assert 'recipes/service.py:store_recipe still says "not implemented yet (F1)"' in refused
    assert "`# @calls store_recipe`" in refused and "plan_week" not in refused  # another feature's stays
    (ws / "recipes/api.py").write_text("# @calls store_recipe\n" + ENTRY)
    assert tb.execute("finish", {"summary": "a contract"})[0] == "a contract"
    (ws / "recipes/api.py").write_text(ENTRY)
    assert Designer(recipes, "recipe-api", "cook").left_out() == []  # a run that is not told the feature



SERVED = ("# @serves cook/scale-a-recipe\ndef api_scale(grams: float, servings: int) -> float:\n"
          "    \"\"\"The endpoint.\"\"\"\n    raise NotImplementedError\n")


def test_the_links_are_read_from_the_serves_lines(recipes, monkeypatch):
    d = Designer(recipes, "recipe-api", "cook", needs=["cook/scale-a-recipe"])
    tb, ws = d.toolbox, d.workspace()
    (ws / "recipes/api.py").write_text(SERVED)
    assert tb.execute("finish", {"summary": "a contract"})[0] == "a contract"
    assert d.links == {"recipes/api.py:api_scale": ["cook/scale-a-recipe"]}
    monkeypatch.setattr(base, "run_agent", lambda *a, **kw: {"ok": True, "result": "designed"})
    fresh = Designer(recipes, "recipe-api", "cook")
    assert fresh.design()["links"] == {"recipes/api.py:api_scale": ["cook/scale-a-recipe"]}


def test_a_serves_line_names_an_agreed_requirement_of_the_project(recipes):
    d = Designer(recipes, "recipe-api", "cook")
    tb, ws = d.toolbox, d.workspace()
    (ws / "recipes/api.py").write_text(SERVED.replace("cook/scale-a-recipe", "cook/round-quantities, cook/nope"))
    refused = tb.execute("finish", {"summary": "done"})[0]
    assert "`@serves cook/round-quantities` above recipes/api.py:api_scale: cook/round-quantities is still a draft" \
        in refused
    assert "`@serves cook/nope` above recipes/api.py:api_scale: there is no requirement cook/nope" in refused
    assert d.links == {}


def test_finish_is_refused_over_what_is_no_contract_line(recipes):
    d = Designer(recipes, "recipe-api", "cook")
    tb, ws = d.toolbox, d.workspace()
    (ws / "recipes/api.py").write_text(
        "# @refuses ValueError\n" + SERVED.replace('The endpoint."""', 'The endpoint.\n\n    Calls: scale\n    """'))
    refused = tb.execute("finish", {"summary": "done"})[0]
    assert "recipes/api.py:api_scale: `@refuses ValueError` does not say when" in refused
    assert "recipes/api.py:api_scale names what it calls in a `Calls:` line of its docstring" in refused
    assert "`# @calls <the names>`" in refused
    # a stub that was there before the run keeps its `Calls:` line
    assert "recipes/scale.py:scale" not in refused


def test_a_refusal_a_requirement_asks_for_is_stated(recipes):
    d = Designer(recipes, "recipe-api", "cook")
    tb, ws = d.toolbox, d.workspace()
    req = ws / "docs/requirements/cook/scale-a-recipe.md"
    req.write_text(req.read_text() + "- 4 → 0: refused\n")
    (ws / "recipes/api.py").write_text(SERVED)
    refused = tb.execute("finish", {"summary": "done"})[0]
    assert 'recipes/api.py:api_scale serves cook/scale-a-recipe, whose example "4 → 0: refused" is a refusal' \
        in refused and "`# @refuses <an exception\'s name or a status> when <the case>`" in refused
    (ws / "recipes/api.py").write_text("# @refuses ValueError when servings is below 1\n" + SERVED)
    assert tb.execute("finish", {"summary": "a contract"})[0] == "a contract"


def test_the_refusal_of_a_program_with_one_function_spells_out_the_edit(monkeypatch, tmp_path):
    """What an 8B needed for a calculator in one file: the call, with the line as it stands in the file."""
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    pid = store.create_project("calc", "test")["id"]
    ws = store.workspace(pid)
    (ws / "calc.py").write_text("# @serves add/print-a-sum\nimport sys\n\n\ndef add(a: int, b: int) -> int:\n"
                                "    \"\"\"The sum.\"\"\"\n    raise NotImplementedError\n")
    d = Designer(pid, "calc", "add", needs=["add/print-a-sum"])
    refused = d.toolbox.execute("finish", {"summary": "done"})[0]
    assert "calc.py line 1: `# @serves add/print-a-sum` belongs to no function" in refused
    assert "what follows it is `import sys`" in refused
    assert ('edit_file(path="calc.py", old="def add(a: int, b: int) -> int:", '
            'new="# @serves add/print-a-sum\\ndef add(a: int, b: int) -> int:")') in refused
    (ws / "calc.py").write_text("x = 1\n")
    assert "There is no function yet" in d.toolbox.execute("finish", {"summary": "done"})[0]
