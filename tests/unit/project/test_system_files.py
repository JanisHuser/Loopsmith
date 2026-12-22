from pathlib import Path

from app.project import system_files

API = """---
title: Recipe API
status: draft
---
Stores recipes and scales their quantities.

## Stack
Python, FastAPI, SQLite

## Talks to
- recipe-app: HTTP, JSON
- model servers (external): HTTP

## Layers
- api
- domain, storage
"""
REL = "docs/architecture/recipe-api.md"


def test_a_system_file_in_its_format_is_read():
    assert system_files.problems(REL, API, by_agent=True) == []
    said = system_files.content(API)
    assert (said["title"], said["status"], said["stack"]) == ("Recipe API", "draft", "Python, FastAPI, SQLite")
    assert said["sentence"] == "Stores recipes and scales their quantities."
    assert said["layers"] == ["api", "domain, storage"] and said["talks_to"][0] == "recipe-app: HTTP, JSON"


def test_what_breaks_the_format_is_named_with_what_to_write():
    def why(text, **kw):
        return " | ".join(system_files.problems(REL, text, **kw))
    assert "one line of stack" in why(API.replace("## Stack\nPython, FastAPI, SQLite\n", ""))
    assert "one line of stack" in why(API.replace("SQLite\n", "SQLite\nand Redis\n"))
    assert 'the section "Classes" is not part of the format' in why(API + "\n## Classes\n- Recipe\n")
    assert "the header field `owner`" in why(API.replace("status: draft", "status: draft\nowner: me"))
    assert "the file of this title is `recipes`" in why(API.replace("Recipe API", "Recipes"))
    assert "2 sentences" in why(API.replace("quantities.", "quantities. It also sends mail."))
    assert "only the user agrees a system" in why(API.replace("status: draft", "status: agreed"), by_agent=True)
    assert why(API.replace("status: draft", "status: agreed")) == ""
    assert "`- name: how`" in why(API.replace("- recipe-app: HTTP, JSON", "- recipe-app"))
    assert "must start with its header" in why("Stores recipes.")


def test_a_system_another_file_talks_to_has_a_file_or_is_marked_external(tmp_path: Path):
    root = tmp_path / "docs/architecture"
    root.mkdir(parents=True)
    refused = system_files.refusal(tmp_path, REL, API)
    assert "names `recipe-app`, which has no system file" in refused and "(external)" in refused
    (root / "recipe-app.md").write_text(
        "---\ntitle: Recipe app\nstatus: draft\n---\nShows recipes.\n\n## Stack\nTypeScript\n")
    assert system_files.refusal(tmp_path, REL, API) == ""


def test_only_the_user_agrees_a_system_and_the_designer_gets_the_agreed_ones(tmp_path: Path):
    root = tmp_path / "docs/architecture"
    root.mkdir(parents=True)
    solo = API.replace("## Talks to\n- recipe-app: HTTP, JSON\n- model servers (external): HTTP\n\n", "")
    (root / "recipe-api.md").write_text(solo)
    (root / "broken.md").write_text("---\ntitle: Broken\nstatus: agreed\n---\nNo stack.\n")
    assert system_files.agreed(tmp_path) == []  # a draft, and an agreed one that breaks the format
    assert system_files.agree(tmp_path, "recipe-api") is True and system_files.agree(tmp_path, "recipe-api") is False
    assert [s["name"] for s in system_files.agreed(tmp_path)] == ["recipe-api"]
    assert "status: agreed" in (root / "recipe-api.md").read_text()
    for name, said in (("broken", "one line of stack"), ("none", "there is no system")):
        try:
            system_files.agree(tmp_path, name)
        except ValueError as e:
            assert said in str(e)
        else:
            raise AssertionError(name)


def test_loopsmiths_own_system_files_keep_the_format():
    root = Path(__file__).resolve().parents[3]
    found = system_files.read(root)
    assert {s["name"] for s in found} >= {"loopsmith", "model-host", "sandbox"}
    assert [s["name"] for s in found if not s["sound"]] == []
