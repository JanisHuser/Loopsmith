from app.domain import budgets, ladder
from app.project import tickets


def leaf(**kw) -> dict:
    return {"id": "TKT-3", "files": ["app/calc.py"], **kw}


def fail(t: dict, kind: str = "run", text: str = "FAILED tests/test_calc.py::test_add") -> dict:
    if kind == "run":
        budgets.spend(t, "runs")
    tickets.record_failure(t, kind, text)
    return t


def test_only_a_ticket_that_names_its_files_is_on_the_ladder():
    assert ladder.on_ladder(leaf()) and not ladder.on_ladder({"id": "TKT-1"}) and not ladder.on_ladder({"files": []})


def test_each_failure_takes_the_ticket_one_step_up():
    t = leaf()
    seen = [ladder.step(t)]
    for kind in ("run", "qa", "run", "run", "qa"):  # QA's failures count like a run's
        fail(t, kind)
        seen.append(ladder.step(t))
    assert seen == ["leaf", "leaf_again", "builder", "diagnose", "user", "user"]


def test_the_runs_go_to_the_leaf_model_then_the_builder_model():
    t = leaf()
    assert ladder.role(t, "leaf") == "leaf:TKT-3" and ladder.role(t, "leaf_again") == "leaf:TKT-3"
    assert ladder.role(t, "builder") == "builder:TKT-3" and ladder.role(t, "diagnose") == "builder:TKT-3"


def test_the_diagnosis_is_taken_once():
    t = fail(fail(fail(leaf())))
    assert ladder.step(t) == "diagnose"
    tickets.diagnosed({"tickets": [t]}, "TKT-3", "supervisor:TKT-3", "Diagnosis (code): ...")
    assert ladder.step(t) == "builder"  # e.g. it asked the user a question, who answered
    fail(t)
    assert ladder.step(t) == "user"


def test_a_contradiction_or_a_question_for_the_user_skips_the_model_steps():
    assert ladder.step(fail(leaf(), "contradiction")) == "user"
    assert ladder.step(fail(leaf(), "needs_user")) == "user"
    t = fail(leaf(), "contradiction", "REQ-1 passed before and fails again: it is a contradiction")
    assert "contradiction" in ladder.why_user(t) and "REQ-1" in ladder.why_user(t)


def test_a_grant_starts_the_ladder_again():
    t = fail(fail(fail(fail(leaf()))))
    assert ladder.step(t) == "user" and "4 times" in ladder.why_user(t)
    budgets.grant(t, "user", "given to the worker by the user")
    assert ladder.step(t) == "builder" and ladder.latest_failure(t) == {}  # not on the leaf model again
    assert ladder.step(fail(t, "contradiction")) == "user"
    budgets.grant(t, "user", "answered")
    assert ladder.step(t) == "builder"  # an old contradiction does not hold it back


def test_a_ticket_given_back_does_not_start_on_the_leaf_model_it_failed_on():
    """The recipe manager's TKT-64: given back by the user with the cause of its seven failures as a note, it
    waited 17 minutes for the leaf model's turn on the GPU, to fail on it twice more before the builder model."""
    t = fail(fail(fail(fail(leaf()))))
    budgets.grant(t, "user", "given to the worker by the user")
    seen = [ladder.step(t)]
    for _ in range(2):
        seen.append(ladder.step(fail(t)))
    assert seen == ["builder", "diagnose", "user"]
    assert "2 more times after it was given back" in ladder.why_user(t)
    once = fail(leaf())  # one failure before the grant: the leaf model had a step left, and starts again
    budgets.grant(once, "user", "given to the worker by the user")
    assert ladder.step(once) == "leaf" and not ladder.given_back(once)
    done = fail(fail(leaf()))  # reopened after it was DONE: what it is sent back for is new
    budgets.grant(done, "qa", "reopened after it was done (F1 QA round 2)")
    assert ladder.step(done) == "leaf" and ladder.step(fail(done)) == "leaf_again"


def test_keys_are_what_the_failures_since_the_grant_were_about():
    t = fail(leaf(), text="No module named 'flask'")
    budgets.grant(t, "user", "again")
    assert ladder.keys(t) == ["0 failed attempt(s)"]
    fail(fail(t), "qa", "REQ-2 check: FAIL")
    assert ladder.keys(t) == ["REQ-2", "tests/test_calc.py::test_add"]
