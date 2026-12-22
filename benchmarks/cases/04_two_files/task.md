Recipes get tags.

- recipes/models.py: `Recipe` gets a field `tags: list[str]`, empty by default.
- recipes/service.py: `RecipeService.search_by_tag(tag: str) -> list[Recipe]` returns the recipes that have this
  tag, compared without regard to upper and lower case, in the order they were added.

Their tests are in tests/test_service.py and fail now.
