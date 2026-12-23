"""app/project/numbers.py: did a change of Loopsmith help?"""
from app.project import numbers, stub_plan

H = 3600


def call(role: str, story: str, tokens: int = 100, ms: int = 60_000) -> dict:
    return {"role": role, "story": story, "prompt": tokens, "completion": 0, "ms": ms}


def project() -> dict:
    stub = {"step": 1, "story": "F1", "state": "filled", "filled_step": 1, "started": 0.0, "filled_at": 600.0,
            "disputes": 0, "changed": 0}
    return {"requirements": [{"id": "REQ-1", "file": "a/x", "done_at": 2 * H}, {"id": "REQ-2", "file": "a/y"}],
            "agreed": {"a/x": 0.0, "a/y": 0.0},
            "plan": {"features": [{"id": "F0", "goal": "start", "requirements": []},
                                  {"id": "F1", "goal": "add", "requirements": ["REQ-1", "REQ-2"]}]},
            "stub_plan": {"stubs": {"m.py:a": stub, "m.py:b": {**stub, "filled_step": 3, "disputes": 2, "changed": 1},
                                    "m.py:c": {**stub, "state": "unfilled", "filled_at": 0.0, "filled_step": 0,
                                               "step": 2}}}}


def test_a_story_says_how_far_its_stubs_went_and_where_its_time_went():
    rows = [call("designer:F1", "F1", ms=240_000), call("verifier", "F1", ms=540_000), call("leaf:m.py:a", "F1"),
            call("leaf:m.py:b", "F1"), call("builder:m.py:b", "F1"), call("planning", "")]
    out = numbers.of(project(), rows)
    skeleton, story = out["stories"]
    assert (story["filled"], story["stubs"], story["per_minute"]) == (2, 3, 0.1)
    assert (story["first_call"], story["at_step"][3], story["disputes"], story["changed"]) == (50, 1, 2, 1)
    assert story["per_hour"] == 0.5  # one requirement done, two hours after it was agreed
    assert (story["kinds"]["Design"]["minutes"], story["kinds"]["Tests"]["minutes"]) == (4.0, 9.0)
    assert story["kinds"]["Attack"] == {"calls": 0, "tokens": 0, "minutes": 0.0}  # it did not run: shown as 0
    assert (skeleton["per_minute"], skeleton["per_hour"], skeleton["disputes"]) == (0.0, 0.0, 0)
    assert out["project"]["kinds"]["Other"]["calls"] == 1 and out["project"]["filled"] == 2


def test_a_stub_has_the_tokens_and_the_time_of_every_call_it_took():
    rows = [call("leaf:m.py:b", "F1"), call("builder:m.py:b", "F1", tokens=900), call("leaf:m.py:c", "F1")]
    a, b, c = numbers.of(project(), rows)["stubs"]
    assert (a["calls"], a["tokens"]) == (0, 0)
    assert (b["step"], b["calls"], b["tokens"], b["minutes"]) == (3, 2, 1000, 2.0)
    assert (c["state"], c["step"], c["tokens"]) == ("unfilled", 2, 100)  # so far


def test_a_project_without_a_plan_has_zeros():
    out = numbers.of({"requirements": []}, [])
    assert out["stories"] == [] and out["stubs"] == [] and out["project"]["per_minute"] == stub_plan.measures(
        stub_plan.new())["per_minute"] == 0.0
