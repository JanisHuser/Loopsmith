from textutil import initials, slugify


def test_slugify_simple():
    assert slugify("Hello World") == "hello-world"


def test_slugify_collapses():
    assert slugify("Hello,  World!") == "hello-world"


def test_initials():
    assert initials("ada lovelace") == "AL"


def test_slugify_edges():
    assert slugify("  --A  b--") == "a-b"
    assert slugify("") == ""
    assert slugify("already-fine") == "already-fine"
