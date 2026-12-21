from recipes.models import Recipe


def test_recipe_defaults():
    assert Recipe("Soup").ingredients == []
    assert Recipe("Soup").minutes == 0
