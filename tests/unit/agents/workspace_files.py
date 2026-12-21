"""Requirement files, a system file and a stub, for the tests of the agents that read them (conftest.py: recipes)."""
FILES = {
    "docs/architecture/recipe-api.md":
        "---\ntitle: Recipe API\nstatus: agreed\n---\nStores recipes.\n\n## Stack\nPython\n",
    "docs/requirements/cook/story.md": "---\ntitle: Cook\n---\nA cook wants quantities for any number of servings.\n",
    "docs/requirements/cook/scale-a-recipe.md":
        "---\ntitle: Scale a recipe\nstatus: agreed\n---\nQuantities follow the servings.\n\n"
        "## Examples\n- 4 → 6: 300 g\n",
    "docs/requirements/cook/round-quantities.md":
        "---\ntitle: Round quantities\nstatus: draft\n---\nQuantities are rounded.\n\n## Examples\n- 1.26 → 1.3\n",
    "recipes/scale.py": "def scale(grams: float, servings: int) -> float:\n    \"\"\"Scale.\"\"\"\n"
                        "    raise NotImplementedError\n",
}

