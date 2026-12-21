import pytest

from recipes.models import Recipe
from recipes.service import RecipeService


def test_add_and_search():
    service = RecipeService()
    service.add(Recipe("Pancakes", ["flour", "milk"], 20))
    service.add(Recipe("Pan pizza"))
    assert [r.title for r in service.search("pan")] == ["Pancakes", "Pan pizza"]
    with pytest.raises(ValueError):
        service.add(Recipe("pancakes"))


def test_recipe_has_tags():
    assert Recipe("Soup").tags == []
    assert Recipe("Soup", tags=["vegan"]).tags == ["vegan"]


def test_search_by_tag():
    service = RecipeService()
    service.add(Recipe("Soup", tags=["Vegan", "quick"]))
    service.add(Recipe("Steak", tags=["quick"]))
    service.add(Recipe("Salad", tags=["vegan"]))
    assert [r.title for r in service.search_by_tag("vegan")] == ["Soup", "Salad"]


def test_tags_are_whole_words_and_not_shared():
    service = RecipeService()
    service.add(Recipe("Soup", tags=["vegan"]))
    assert service.search_by_tag("veg") == []
    assert service.search_by_tag("QUICK") == []
    first, second = Recipe("A"), Recipe("B")
    first.tags.append("x")
    assert second.tags == []
    assert Recipe("Old way", ["a"], 5).minutes == 5
