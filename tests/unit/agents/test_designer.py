from app.agents import base
from app.agents.designer import Designer


def test_the_task_holds_the_system_the_story_and_its_requirements(recipes):
    text = Designer(recipes, "recipe-api", "cook").task()
    assert "THE SYSTEM (recipe-api)" in text and "## Stack\nPython" in text
    assert "--- docs/requirements/cook/story.md" in text and "- 4 → 6: 300 g" in text and "recipes/" in text


def test_an_entry_point_is_linked_to_agreed_requirements_only(recipes):
    d = Designer(recipes, "recipe-api", "cook")
    assert d.link_entry_point("recipes/scale.py:scale", "cook/scale-a-recipe") == \
        "linked recipes/scale.py:scale to cook/scale-a-recipe"
    missing = d.link_entry_point("recipes/scale.py:scale", "cook/no-such")
    assert missing.startswith("error: there is no requirement cook/no-such") and "<story>/<name>" in missing
    draft = d.link_entry_point("recipes/scale.py:round", "cook/round-quantities")
    assert draft.startswith("error: cook/round-quantities is still a draft") and "agreed requirements only" in draft
    assert d.link_entry_point("", "cook/scale-a-recipe").startswith("error: give the entry point")
    assert d.links == {"recipes/scale.py:scale": ["cook/scale-a-recipe"]}
    for path in ("docs/requirements/cook/scale-a-recipe.md", "cook/scale-a-recipe.md"):  # its file says the same
        assert d.link_entry_point("recipes/scale.py:other", path) == \
            "linked recipes/scale.py:other to cook/scale-a-recipe"
    assert d.links["recipes/scale.py:other"] == ["cook/scale-a-recipe"]


def test_it_writes_stubs_and_nothing_else(recipes, monkeypatch):
    def agent(pid, role, system, task, tb, **kw):
        assert role == "designer:recipe-api" and "SKILL: design-stubs" in system
        assert tb.execute("write_file", {"path": "recipes/units.py", "content": "x = 1\n"})[0].startswith("wrote")
        assert "Verifier" in tb.execute("write_file", {"path": "tests/test_units.py", "content": "x\n"})[0]
        assert "error" in tb.execute("write_file", {"path": "docs/requirements/cook/new.md", "content": "x\n"})[0]
        tb.execute("link_entry_point", {"entry": "recipes/scale.py:scale", "requirements": "cook/scale-a-recipe"})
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
    assert "recipes/units.py:convert has a body of 7 lines" in refused and "raise NotImplementedError" in refused
    assert "has no entry point: write the contract line `# @serves cook/scale-a-recipe` directly above" in refused
    assert "api_scale" not in refused and d.bodies() == {"recipes/units.py:convert": 7}
    d.link_entry_point("recipes/nope.py:scale", "cook/scale-a-recipe")
    assert "the entry point recipes/nope.py:scale is no function of the project" in tb.execute(
        "finish", {"summary": "done"})[0]
    d.links.clear()
    d.link_entry_point("recipes/api.py:api_scale", "cook/scale-a-recipe")
    (ws / "recipes/units.py").write_text(BODY.split("    table")[0] + "    raise NotImplementedError\n")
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


SERVICE = ('def store_recipe(name: str) -> int:\n    """Store it."""\n'
           '    raise NotImplementedError("not implemented yet (F1)")\n\n\n'
           'def plan_week(day: str) -> int:\n    raise NotImplementedError("not implemented yet (F2)")\n')
ENTRY = 'def api_store(name: str) -> int:\n    """The endpoint."""\n    raise NotImplementedError\n'


def test_finish_is_refused_while_a_function_of_the_story_is_reached_from_no_entry_point(recipes):
    """The endpoints were stubs, the service functions behind them stayed the skeleton's placeholders: only a stub
    gets a body, so no endpoint could pass a test."""
    d = Designer(recipes, "recipe-api", "cook", feature="F1")
    tb, ws = d.toolbox, d.workspace()
    (ws / "recipes/service.py").write_text(SERVICE)
    (ws / "recipes/api.py").write_text(ENTRY)
    d.link_entry_point("recipes/api.py:api_store", "cook/scale-a-recipe")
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
    assert tb.execute("finish", {"summary": "a contract"})[0] == "a contract"  # no link_entry_point was called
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
