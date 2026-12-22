from app.workspace import contracts
from app.workspace.contracts import Contract, Refusal

PY = '''import x

# an ordinary comment
# @serves manage-recipes/create-a-recipe, docs/requirements/manage-recipes/label-a-recipe.md
# @calls RecipeService.create_recipe
# @refuses 400 when the name is empty
# @refuses ValueError when servings is below 1
@router.post("/")
async def create_recipe(recipe):
    """Store it."""
'''.split("\n")


def test_the_lines_above_a_function_are_its_contract():
    got = contracts.above(PY, 8, "#")
    assert got == Contract(("manage-recipes/create-a-recipe", "manage-recipes/label-a-recipe"),
                           ("RecipeService.create_recipe",),
                           (Refusal("400", "the name is empty"), Refusal("ValueError", "servings is below 1")), 3)
    assert got and got.refused() == {"400", "ValueError"}


def test_one_parser_reads_every_language():
    ts = ["// @calls toGrams, Recipe.total", "// @refuses RangeError when servings is below 1",
          "export function scale(recipe: Recipe, servings: number): Recipe {"]
    got = contracts.above(ts, 3, contracts.mark_of("src/scale.ts"))
    assert got.calls == ("toGrams", "Recipe.total") and got.refuses == (Refusal("RangeError", "servings is below 1"),)
    assert contracts.mark_of("a/b.py") == "#" and contracts.mark_of("a.tsx") == "//" and contracts.mark_of("a.md") == ""


def test_a_function_without_tagged_lines_has_no_contract():
    rows = ["# says what it is for", "def scale(x):", "    pass", "", "def other(): pass"]
    assert contracts.above(rows, 2, "#") == Contract() and not contracts.above(rows, 2, "#")
    assert contracts.above(rows, 5, "#") == Contract() and contracts.above(["def f(): pass"], 1, "#") == Contract()


def test_a_blank_line_ends_the_contract():
    rows = ["# @calls to_grams", "", "# @calls total", "def scale(x):"]
    assert contracts.above(rows, 4, "#").calls == ("total",)
    assert contracts.detached(rows, "#", {4}) == [(1, "# @calls to_grams")]
    assert contracts.detached(rows, "#", {4, 2}) == []  # a function that starts right below the line has it


def test_a_line_that_is_no_contract_says_what_to_write():
    rows = ["# @returns a recipe", "# @refuses ValueError", "# @refuses a bad thing when it is bad", "def f(): pass"]
    unknown, no_when, no_name = contracts.above(rows, 4, "#").problems
    assert "`@returns` is no contract line" in unknown and "`@serves`, `@calls` and `@refuses`" in unknown
    assert "does not say when" in no_when and "@refuses <an exception's name or a status> when" in no_when
    assert "names neither an exception nor a status" in no_name
    assert contracts.detached(["# @returns x", "", "def f(): pass"], "#", {3}) == []  # only the three tags count


def test_a_decorator_is_no_contract_line():
    rows = ["@router.get('/')", "def f(): pass"]
    assert contracts.above(rows, 1, "#") == Contract() and contracts.detached(rows, "#", {1}) == []
