import json

import pytest

from app.agents import reviewer
from app.agents.reviewer import BodyReviewer, Reviewer
from app.core import store

REQ = {"id": "REQ-4", "title": "Vendors", "description": "", "verification": "automated", "priority": "must",
       "acceptance_criteria": ["adds a vendor", "lists discounts"]}


@pytest.fixture
def pid(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("reviewed", "test")
    p["requirements"] = [dict(REQ)]
    p["plan"] = {"stack": "py", "contract": "c", "tasks": [], "features": []}
    store.save(p)
    return p["id"]


def submit(r, **verdict):
    return r.toolbox.execute("submit_verdict", verdict)


def test_a_fail_names_the_criterion_that_is_not_met(pid):
    """The recipe manager's REQ-4: "all 14 acceptance criteria are covered. However, the structure and quality goals
    are not met": a FAIL, and four finished tickets went back to their workers to "fix the lint errors"."""
    r = Reviewer(pid, store.load(pid)["requirements"][0], "exit 0", "tests: PASS")
    lint = {"passed": False, "tickets": "TKT-18",
            "evidence": "All criteria are covered. However, the structure and quality goals are not met.",
            "fix_instructions": "Fix the lint errors and rename the directories to snake_case."}
    out, done = submit(r, **lint)
    assert not done and out.startswith("error: verdict not taken: a FAIL names the acceptance criterion")
    assert "REQ-4.1 to REQ-4.2" in out and "passed=true" in out
    out, done = submit(r, passed=False, evidence="REQ-4.2 is not met: GET /vendors/1/discounts answers 404.",
                       fix_instructions="Add the route in src/app/api/vendors.py")
    assert done and json.loads(out)["outcome"] == "FAIL"
    out, done = submit(r, passed=True, evidence="Every criterion holds; lint findings remain.")
    assert done and json.loads(out)["passed"]


def test_a_fail_without_a_criterion_stands_after_it_was_sent_back_twice(pid):
    r = Reviewer(pid, store.load(pid)["requirements"][0], "exit 0")
    vague = {"passed": False, "evidence": "It does not work.", "fix_instructions": "Fix it."}
    assert [submit(r, **vague)[1] for _ in range(reviewer.VERDICT_REFUSALS + 1)] == [False, False, True]
    r.__dict__.pop("toolbox", None)  # the judge's second run: the count is the verdict's, not the run's
    assert submit(r, **vague)[1]


def test_other_verdicts_are_taken_as_they_are(pid):
    r = Reviewer(pid, store.load(pid)["requirements"][0], "exit 1")
    assert submit(r, passed=False, check_is_wrong=True, evidence="The check asserts a route nobody asked for.")[1]
    assert submit(r, passed=False, needs_review=True, evidence="unclear", missing="Is CSV import in scope?")[1]
    assert submit(r, passed=False, evidence="vendors are not stored", repro_steps="POST /vendors; see REQ_4_1")[1]
    old = Reviewer(pid, {**REQ, "acceptance_criteria": []}, "")  # no criteria to name
    assert submit(old, passed=False, evidence="nothing is built")[1]
    assert "static analysis" not in r.task() and "THIS ROUND (test / run):" in r.task()


def test_the_reviewer_of_bodies_gets_the_requirement_and_its_stubs(recipes):
    r = BodyReviewer(recipes, "cook/scale-a-recipe", ["recipes/scale.py:scale", "recipes/units.py:to_grams"])
    text = r.task()
    assert r.role == "reviewer:cook/scale-a-recipe" and "SKILL: review-bodies" in r.system()
    assert "REQUIREMENT (cook/scale-a-recipe)" in text and "- 4 → 6: 300 g" in text
    assert "STUBS THAT SERVE IT:\n- recipes/scale.py:scale\n- recipes/units.py:to_grams" in text
    tb = r.toolbox
    assert tb.mode == "reviewer" and not {"write_file", "edit_file"} & set(tb.names)
