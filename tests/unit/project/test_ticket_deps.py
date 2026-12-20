from app.project import ticket_deps


def t(tid, status="backlog", deps=()):
    return {"id": tid, "status": status, "depends_on": list(deps)}


ALL = [t("TKT-8", "done"), t("TKT-9", "review", ["TKT-8"]), t("TKT-10", deps=["TKT-9"]), t("TKT-11", "failed")]


def test_only_direct_dependencies_are_kept():
    assert ticket_deps.direct(ALL, ["TKT-8", "TKT-9", "TKT-9"]) == ["TKT-9"]
    assert ticket_deps.direct(ALL, ["TKT-8", "TKT-11"]) == ["TKT-8", "TKT-11"]
    assert ticket_deps.reachable(ALL, ["TKT-10"]) == {"TKT-9", "TKT-8"}


def test_cycles_are_detected():
    assert ticket_deps.would_cycle(ALL, "TKT-8", ["TKT-10"])
    assert ticket_deps.would_cycle(ALL, "TKT-8", ["TKT-8"])
    assert not ticket_deps.would_cycle(ALL, "TKT-10", ["TKT-8"])


def test_a_dependency_is_met_only_when_done():
    assert ticket_deps.unmet(ALL, ALL[2]) == ["TKT-9"]  # in review: built, but not through QA
    assert ticket_deps.unmet(ALL, ALL[1]) == []
    assert ticket_deps.unmet(ALL, t("x", deps=["TKT-404"])) == []  # a deleted ticket holds nothing up
    assert ticket_deps.broken(ALL, t("x", deps=["TKT-11", "TKT-8"])) == ["TKT-11"]
    assert ticket_deps.dependents(ALL, "TKT-9") == ["TKT-10"]


def test_cycles_in_existing_data_are_found_with_their_path():
    loop = [t("TKT-1", deps=["TKT-3"]), t("TKT-2", deps=["TKT-1"]), t("TKT-3", deps=["TKT-2"]),
            t("TKT-4", deps=["TKT-3"]), t("TKT-5")]
    assert ticket_deps.on_cycle(loop) == {"TKT-1", "TKT-2", "TKT-3"} and ticket_deps.on_cycle(ALL) == set()
    assert ticket_deps.cycle_path(loop, "TKT-1") == ["TKT-1", "TKT-3", "TKT-2", "TKT-1"]
    assert ticket_deps.cycle_path(loop, "TKT-4") == []


def test_the_family_of_a_ticket_is_its_ancestors_and_descendants():
    tree = [{"id": "A"}, {"id": "B", "parent": "A"}, {"id": "C", "parent": "B"}, {"id": "D", "parent": "A"},
            {"id": "E"}]
    assert ticket_deps.family(tree, "B") == {"A", "C"} and ticket_deps.family(tree, "A") == {"B", "C", "D"}
    assert ticket_deps.family(tree, "C") == {"A", "B"} and ticket_deps.family(tree, "E") == set()
    assert ticket_deps.family(tree, "NEW", parent="B") == {"A", "B"}  # a ticket that is not in the list yet
    loop = [{"id": "A", "parent": "B"}, {"id": "B", "parent": "A"}]  # data written by hand: it ends
    assert ticket_deps.family(loop, "A") == {"B"}
