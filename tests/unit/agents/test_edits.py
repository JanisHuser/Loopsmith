from app.agents import edits

FILE = "class A:\n    def f(self):\n        x = 1   \n        return x\n\n    def g(self):\n        return 2\n"


def put(text, old, new):
    found = edits.locate(text, old, new)
    assert not isinstance(found, int), found
    start, end, what = found
    return text[:start] + what + text[end:]


def test_lines_that_differ_in_trailing_whitespace_are_found():
    assert put(FILE, "        x = 1\n        return x\n", "        return 1\n") == FILE.replace(
        "        x = 1   \n        return x\n", "        return 1\n")
    assert put("a  \nb\n", "a\nb", "c") == "c\n"  # the line end after `old` stays


def test_one_indentation_more_or_less_is_found_and_new_is_shifted():
    out = put(FILE, "def f(self):\n    x = 1\n    return x\n", "def f(self):\n    return 1\n")
    assert out == "class A:\n    def f(self):\n        return 1\n\n    def g(self):\n        return 2\n"
    deep = "            def g(self):\n                return {}"
    out = put(FILE, deep.format(2), deep.format(3))
    assert out.endswith("    def g(self):\n        return 3\n")
    tabs = "def f():\n\tif x:\n\t\treturn 1\n"
    assert put(tabs, "if x:\n\treturn 1\n", "if y:\n\treturn 2\n") == "def f():\n\tif y:\n\t\treturn 2\n"
    assert put(FILE, "\n    def g(self):\n        return 2\n", "\n    def g(self):\n        return 4\n").endswith(
        "\n\n    def g(self):\n        return 4\n")  # the blank line in front of `old` is not doubled


def test_a_blank_line_more_or_less_is_no_difference():
    code = "import os\n\n\ndef f():\n    a = 1\n\n    b = 2\n    return a + b\n"
    out = put(code, "def f():\n    a = 1\n    b = 2\n    return a + b\n", "def f():\n    return 3\n")
    assert out == "import os\n\n\ndef f():\n    return 3\n"
    out = put(code, "a = 1\n\n\nb = 2", "a = 1\nb = 3")  # and one indentation
    assert out == "import os\n\n\ndef f():\n    a = 1\n    b = 3\n    return a + b\n"
    assert edits.locate("a = 1\n\nb = 2\nx\na = 1\nb = 2\n", "a = 1\n\n\nb = 2", "c") == 2


def test_a_place_that_is_not_clear_is_none():
    assert edits.locate(FILE, "return 9\n", "x") == 0  # not there
    assert edits.locate("a = 1\n\nif x:\n    a = 1\n", "  a = 1\n", "  a = 2\n") == 2  # two places
    assert edits.locate(FILE, "class A:\ndef f(self):\n        x = 1\n", "x") == 0  # not one indentation
    assert edits.locate(FILE, "        def g(self):\n            return 2\n", "        def g(self):\n  return 3\n") == 0
    assert edits.locate(FILE, "\n\n", "x") == 0  # only blank lines: nothing to go by


def test_an_edit_that_is_applied_already_is_recognised():
    assert edits.applied(FILE, "def f(self):\n    return 0\n", "def f(self):\n    x = 1\n    return x\n") == (2, 4)
    assert edits.applied(FILE, "y = 2", "return 2") is None  # one line: could be anywhere
    assert edits.applied(FILE, "def g(self):\n    return 2\n", "def g(self):\n    return 2") is None  # no change asked
    assert edits.applied(FILE, "a\nb", "def h(self):\n    return 3\n") is None


def test_a_miss_shows_a_short_file_whole_and_the_closest_part_of_a_long_one():
    out = edits.miss(FILE, "def f(self):\n    return 7\n", "x")
    assert out.startswith("error: `old` text not found. The whole file as it is now (7 lines):\n    1| class A:")
    assert out.endswith("Copy `old` from these lines exactly (without the line numbers).")
    long = "".join(f"def f{i}():\n    return {i}\n\n" for i in range(40))
    out = edits.miss(long, "def f17():\n    return 71\n", "x")
    assert out.startswith("error: `old` text not found. The closest part of the file is lines")
    assert "   52| def f17():" in out and "   53|     return 17" in out and "    1| def f0" not in out
    assert edits.miss(long, "zzz qqq", "x") == ("error: `old` text not found. Re-read the file and copy the snippet "
                                                "exactly.")
    assert "matches 3 places" in edits.miss(long, "x", "y", 3)


def test_a_snippet_copied_with_read_files_line_numbers_loses_them():
    """The 8B sent `old` as it stood in its read: "   75|             x = 1"."""
    assert edits.unnumbered("   75|     x = 1\n   76| \n   77|     return x") == "    x = 1\n\n    return x"
    assert edits.unnumbered("    1| a\n\n    3| c\n") == "a\n\nc\n"  # a blank line in between carries none
    assert edits.unnumbered("12| a") == "a"


def test_ordinary_text_is_not_taken_for_numbered_lines():
    assert edits.unnumbered("x = 1\nreturn x") is None
    assert edits.unnumbered("    1| a\nreturn x") is None  # not every line: left as it is
    assert edits.unnumbered("a | b\nc | d") is None and edits.unnumbered("") is None
    assert edits.unnumbered("total = 3|4") is None
