from pathlib import Path

import pytest

from app.project import feature_plan, filed, requirement_files

STORY = "---\ntitle: Cook for more people\n---\nA cook with guests wants the quantities for any number of servings.\n"
SCALE = ("---\ntitle: Scale a recipe\nstatus: {status}\n---\nQuantities follow the number of servings.\n\n## Examples\n"
         "- 4 servings, 200 g flour → 6 servings: 300 g flour\n- 4 servings → 0 servings: refused\n")
ROUND = ("---\ntitle: Round a quantity\nstatus: {status}\n---\nA scaled quantity is rounded to a kitchen amount.\n\n"
         "## Examples\n- 312 g → 310 g\n")


def write(root: Path, story: str, name: str, text: str) -> None:
    folder = root / requirement_files.ROOT / story
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.md").write_text(text)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    write(tmp_path, "cook-for-more-people", "story", STORY)
    write(tmp_path, "cook-for-more-people", "scale-a-recipe", SCALE.format(status="agreed"))
    return tmp_path


def project(**kw) -> dict:
    return {"requirements": [], "stories": [], **kw}


def test_nothing_is_built_from_a_draft_and_an_agreed_story_becomes_requirements(root):
    write(root, "cook-for-more-people", "round-a-quantity", ROUND.format(status="draft"))
    p = project()
    assert filed.sync(p, root) == {"added": [], "changed": [], "removed": [], "replaced": [], "stories": []}
    assert p["requirements"] == [] and filed.waiting(root) == ["cook-for-more-people: 1 draft(s) to agree"]
    assert requirement_files.agree(root, "cook-for-more-people") == ["cook-for-more-people/round-a-quantity"]
    report = filed.sync(p, root, now=100.0)
    assert report["added"] == ["cook-for-more-people/round-a-quantity", "cook-for-more-people/scale-a-recipe"]
    scale = p["requirements"][1]
    assert (scale["id"], scale["file"], scale["title"]) == ("REQ-2", "cook-for-more-people/scale-a-recipe",
                                                             "Scale a recipe")
    assert scale["description"] == "Quantities follow the number of servings." and scale["verification"] == "automated"
    assert scale["acceptance_criteria"] == ["4 servings, 200 g flour → 6 servings: 300 g flour",
                                            "4 servings → 0 servings: refused"]
    assert scale["criteria_ids"] == ["REQ-2.1", "REQ-2.2"]
    story = p["stories"][0]
    assert (story["id"], story["folder"], story["requirements"], story["ready"]) == \
        ("US-1", "cook-for-more-people", ["REQ-1", "REQ-2"], True)
    assert filed.only(p) and filed.waiting(root) == []
    assert not any(filed.sync(p, root).values())  # nothing changed: nothing is touched


def test_a_changed_requirement_loses_its_check_and_one_that_is_a_draft_again_is_no_requirement(root):
    p = project(requirements=[{"id": "REQ-1", "title": "Old one", "description": "", "acceptance_criteria": ["x"],
                               "verification": "automated", "priority": "must"}])
    filed.sync(p, root)
    old, scale = p["requirements"]
    assert (old["id"], scale["id"]) == ("REQ-1", "REQ-2") and not filed.only(p)  # what had no file stays as it is
    scale.update(check={"command": "pytest"}, result={"passed": True})
    write(root, "cook-for-more-people", "scale-a-recipe", SCALE.format(status="agreed").replace("300 g", "301 g"))
    assert filed.sync(p, root)["changed"] == ["cook-for-more-people/scale-a-recipe"]
    assert (p["requirements"][1]["id"], p["requirements"][1]["check"], p["requirements"][1]["result"]) == \
        ("REQ-2", None, None)
    write(root, "cook-for-more-people", "scale-a-recipe", SCALE.format(status="draft"))
    assert filed.sync(p, root)["removed"] == ["cook-for-more-people/scale-a-recipe"]
    assert [r["id"] for r in p["requirements"]] == ["REQ-1"] and p["stories"] == [] and p["agreed"] == {}


def test_a_story_whose_file_breaks_the_format_or_has_no_story_file_is_not_built(root):
    write(root, "plan-the-week", "pick-meals", ROUND.format(status="agreed").replace("Round a quantity", "Pick meals"))
    write(root, "cook-for-more-people", "round-a-quantity",
          ROUND.format(status="agreed").replace("## Examples", "## Notes"))
    p = project()
    filed.sync(p, root)
    assert p["requirements"] == []
    assert filed.waiting(root) == ["cook-for-more-people: round-a-quantity break(s) the format",
                                   "plan-the-week: no story.md"]


def plan() -> dict:
    d = {"stack": "python", "contract": "c", "tasks": [], "features": []}
    feature_plan.normalize(d, [], [])
    return d


def test_stories_become_features_in_the_order_they_were_agreed(root):
    write(root, "a-later-story", "story", STORY.replace("Cook for more people", "A later story"))
    write(root, "a-later-story", "round-a-quantity", ROUND.format(status="draft"))
    p = project(plan=plan())
    assert filed.sync(p, root, now=100.0)["stories"] == ["cook-for-more-people"]
    requirement_files.agree(root, "a-later-story")
    assert filed.sync(p, root, now=200.0)["stories"] == ["a-later-story"]  # agreed later: built later
    feats = p["plan"]["features"]
    assert [(f["id"], f.get("folder"), f["requirements"], f["status"]) for f in feats] == [
        ("F0", None, [], "todo"), ("F1", "cook-for-more-people", ["REQ-1"], "todo"),
        ("F2", "a-later-story", ["REQ-2"], "todo")]
    assert feats[1]["goal"] == "Cook for more people" and feats[1]["stories"] == ["US-1"]
    assert [t["feature"] for t in p["plan"]["tasks"]][-2:] == ["F1", "F2"]


def test_a_built_story_whose_requirements_changed_is_designed_and_built_again(root):
    p = project(plan=plan())
    filed.sync(p, root)
    p["plan"]["features"][1].update(status="done", designed=True)
    write(root, "cook-for-more-people", "round-a-quantity", ROUND.format(status="agreed"))
    assert filed.sync(p, root)["added"] == ["cook-for-more-people/round-a-quantity"]
    f = p["plan"]["features"][1]
    assert (f["status"], f["designed"]) == ("todo", False) and sorted(f["requirements"]) == ["REQ-1", "REQ-2"]


def test_a_story_that_is_no_longer_agreed_is_no_feature_unless_somebody_worked_on_it(root):
    p = project(plan=plan())
    filed.sync(p, root)
    write(root, "cook-for-more-people", "scale-a-recipe", SCALE.format(status="draft"))
    filed.sync(p, root)
    assert [f["id"] for f in p["plan"]["features"]] == ["F0"]
    assert [t["feature"] for t in p["plan"]["tasks"]] == ["F0"]
    requirement_files.agree(root, "cook-for-more-people")
    filed.sync(p, root)
    p["tickets"] = [{"id": "TKT-1", "feature": "F1"}]
    write(root, "cook-for-more-people", "scale-a-recipe", SCALE.format(status="draft"))
    filed.sync(p, root)
    assert [(f["id"], f["requirements"]) for f in p["plan"]["features"]] == [("F0", []), ("F1", [])]


def test_code_writes_done_into_the_file_of_a_requirement_that_passed(root):
    p = project()
    filed.sync(p, root)
    assert filed.done(p, root) == []
    p["requirements"][0]["result"] = {"passed": True}
    assert filed.done(p, root) == ["cook-for-more-people/scale-a-recipe"] and filed.done(p, root) == []
    text = (root / requirement_files.ROOT / "cook-for-more-people/scale-a-recipe.md").read_text()
    assert "status: done" in text and requirement_files.problems("x/scale-a-recipe.md", text) == []
    assert not any(filed.sync(p, root).values())  # done is still agreed: nothing is built anew
    assert filed.said({"added": ["a/b"], "changed": [], "removed": ["a/c"], "replaced": [], "stories": ["a"]}) == \
        "1 new: a/b; 1 no longer agreed: a/c; 1 stories to build: a"


def legacy() -> dict:
    """A project from before the files: two stories on one requirement, a requirement of its own, one untouched."""
    req = {"description": "", "acceptance_criteria": ["x"], "verification": "automated", "priority": "must"}
    p = project(requirements=[{"id": "REQ-1", "title": "Scaling and rounding", **req},
                              {"id": "REQ-2", "title": "Cook for more people", **req},
                              {"id": "REQ-3", "title": "Unit conversion", **req}],
                stories=[{"id": "US-1", "title": "Cook for More People", "requirements": ["REQ-1"]},
                         {"id": "US-2", "title": "Round a quantity", "requirements": ["REQ-1"]}],
                plan={"stack": "python", "contract": "c", "tasks": [],
                      "features": [{"id": "F1", "goal": "Cooking", "stories": ["US-1", "US-2"],
                                    "requirements": ["REQ-1", "REQ-2"]},
                                   {"id": "F2", "goal": "Units", "requirements": ["REQ-3"]}]})
    feature_plan.normalize(p["plan"], ["REQ-1", "REQ-2", "REQ-3"], p["stories"])
    return p


def test_an_agreed_story_takes_the_place_of_what_it_was_written_from(root):
    p = legacy()
    report = filed.sync(p, root)
    # the story of that name, and the requirement of that name; REQ-1 stays: its other story is not a folder yet
    assert report["replaced"] == ["REQ-2", "US-1"] and "replaced by them: REQ-2, US-1" in filed.said(report)
    assert [(r["id"], r.get("file")) for r in p["requirements"]] == [
        ("REQ-1", None), ("REQ-3", None), ("REQ-4", "cook-for-more-people/scale-a-recipe")]  # REQ-2 is not given again
    assert [(s["id"], s.get("folder")) for s in p["stories"]] == [("US-2", None), ("US-3", "cook-for-more-people")]
    feats = {f["id"]: f for f in p["plan"]["features"]}
    assert (feats["F1"]["stories"], feats["F1"]["requirements"]) == (["US-2"], ["REQ-1"])  # it keeps what it did
    assert (feats["F3"]["folder"], feats["F3"]["requirements"]) == ("cook-for-more-people", ["REQ-4"])
    write(root, "round-a-quantity", "story", STORY.replace("Cook for more people", "Round a quantity"))
    write(root, "round-a-quantity", "round-a-quantity", ROUND.format(status="agreed"))
    report = filed.sync(p, root)
    assert report["replaced"] == ["REQ-1", "US-2"]  # every story of REQ-1 is a folder now
    assert [r["id"] for r in p["requirements"]] == ["REQ-3", "REQ-4", "REQ-5"] and p["req_next"] == 5
    assert not any(filed.sync(p, root).values())


def test_a_draft_replaces_nothing(root):
    write(root, "cook-for-more-people", "scale-a-recipe", SCALE.format(status="draft"))
    p = legacy()
    assert not any(filed.sync(p, root).values()) and [r["id"] for r in p["requirements"]] == ["REQ-1", "REQ-2", "REQ-3"]
