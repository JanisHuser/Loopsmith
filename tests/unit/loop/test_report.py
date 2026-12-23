from app.loop import report


def test_a_history_line_says_what_the_round_was():
    assert report.history_line({"iteration": 2, "label": "TKT-3 QA", "passed": [], "failed": [],
                                "gates": {"tests": True, "run": None, "structure": True, "quality": False}}) == (
        "- TKT-3 QA (iteration 2): no requirement in scope · gates: tests ✅ structure ✅ quality ❌")
    assert report.history_line({"iteration": 4, "label": "F2 QA round 1", "passed": ["REQ-2"],
                                "failed": ["REQ-1"]}) == (
        "- F2 QA round 1 (iteration 4): passing REQ-2, failing REQ-1")
    assert report.history_line({"iteration": 0, "passed": [], "failed": ["REQ-1"]}) == (
        "- iteration 0: passing none, failing REQ-1")


def test_a_request_for_review_lists_what_was_delivered():
    p = {"requirements": [{"id": "REQ-1", "title": "Add two numbers"}, {"id": "REQ-2", "title": "Subtract"}],
         "plan": {"features": [{"id": "F0", "goal": "start", "status": "done", "requirements": []},
                               {"id": "F1", "goal": "Calculate", "status": "done", "requirements": ["REQ-1"]},
                               {"id": "F2", "goal": "More", "status": "active", "requirements": ["REQ-2"]}]}}
    assert report.proposal(p) == "## Calculate\n- Add two numbers\n"
    assert report.proposal({"requirements": []}) == "No story is delivered yet.\n"
