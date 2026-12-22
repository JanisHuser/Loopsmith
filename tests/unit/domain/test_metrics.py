from app.domain import metrics

H = 3600.0


def run(group, ended, outcome="finished", seconds=600.0, llm_ms=120000.0, finishes=1, refused=0):
    return {"group": group, "role": f"{group}:TKT-1", "ended": ended, "outcome": outcome, "seconds": seconds,
            "llm_ms": llm_ms, "finishes": finishes, "refused": refused, "calls": 5, "steps": 5}


def project():
    return {"id": "p", "tickets": [
        {"id": "TKT-1", "history": [{"status": "in_progress", "t": 1 * H}, {"status": "done", "t": 2.5 * H}],
         "failures": [{"t": 1.5 * H, "kind": "run"}, {"t": 2.2 * H, "kind": "qa"}]},
        {"id": "TKT-2", "history": [{"status": "failed", "t": 2.8 * H}, {"status": "done", "t": 9 * H}],
         "failures": [{"t": 2.7 * H, "kind": "contradiction"}, {"t": 0.5 * H, "kind": "qa"}]},
        {"id": "TKT-3"}]}


def test_a_stretch_of_time_counts_what_ended_in_it_and_what_came_of_the_tickets():
    rows = [run("builder", 2.1 * H), run("builder", 2.9 * H, "no_progress", finishes=2, refused=2),
            run("leaf", 2.4 * H, "step_limit", finishes=0), run("qa", 2.6 * H),
            run("builder", 1.9 * H), run("builder", 3.0 * H)]  # before it, and at its end: not in it
    w = metrics.window(project(), rows, 2 * H, 3 * H)
    assert (w["minutes"], w["done"], w["done_per_minute"], w["minutes_per_done"]) == (60.0, 1, 0.0167, 60.0)
    two = metrics.window(project(), rows, 2 * H, 10 * H)  # TKT-2 became DONE at hour 9
    assert (two["minutes"], two["done"], two["done_per_minute"], two["minutes_per_done"]) == (480.0, 2, 0.0042, 240.0)
    assert (w["qa_fail"], w["run_fail"], w["given_up"]) == (1, 1, 1)
    assert (w["runs"], w["finished_share"], w["refused_share"]) == (4, 0.5, 0.5)
    assert (w["model_minutes"], w["model_minutes_per_done"]) == (8.0, 8.0)
    assert w["by_group"]["builder"] == {"runs": 2, "finished": 1, "finished_share": 0.5, "minutes": 20.0,
                                        "refused": 2, "finishes": 3}
    assert sorted(w["by_group"]) == ["builder", "leaf", "qa"]


def test_an_empty_stretch_is_all_zero_and_divides_by_nothing():
    w = metrics.window(project(), [], 20 * H, 22 * H)
    assert (w["minutes"], w["done"], w["runs"], w["finished_share"], w["refused_share"]) == (120.0, 0, 0, 0.0, 0.0)
    assert w["model_minutes_per_done"] is None and w["minutes_per_done"] is None and w["by_group"] == {}
    assert metrics.window({"id": "p"}, [], 5.0, 5.0)["done_per_minute"] == 0.0  # no length: no division by zero
