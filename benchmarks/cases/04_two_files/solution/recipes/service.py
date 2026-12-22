from recipes.models import Recipe


class RecipeService:
    """The recipes of one household, in the order they were added."""

    def __init__(self) -> None:
        self._recipes: list[Recipe] = []

    def add(self, recipe: Recipe) -> Recipe:
        if any(r.title.lower() == recipe.title.lower() for r in self._recipes):
            raise ValueError(f"there is a recipe named {recipe.title} already")
        self._recipes.append(recipe)
        return recipe

    def all(self) -> list[Recipe]:
        return list(self._recipes)

    def search(self, text: str) -> list[Recipe]:
        """The recipes whose title contains the text, whatever its case."""
        return [r for r in self._recipes if text.lower() in r.title.lower()]

    def search_by_tag(self, tag: str) -> list[Recipe]:
        """The recipes that have this tag, whatever its case, in the order they were added."""
        return [r for r in self._recipes if tag.lower() in (t.lower() for t in r.tags)]
