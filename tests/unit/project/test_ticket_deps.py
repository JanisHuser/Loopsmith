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


def test_what_a_ticket_waits_for_includes_its_ancestors_dependencies_and_its_sub_tasks():
    tree = [{"id": "T1"}, {"id": "T2", "depends_on": ["T1"]}, {"id": "T3", "parent": "T2"},
            {"id": "T4", "parent": "T3", "depends_on": ["T9"]}, {"id": "T5", "parent": "T2", "status": "cancelled"},
            {"id": "T9", "status": "done"}]
    w = ticket_deps.waits(tree)
    assert w["T4"] == [("T9", "T4"), ("T1", "T2")] and w["T3"] == [("T1", "T2"), ("T4", "")]
    assert w["T2"] == [("T1", "T2"), ("T3", "")] and "T5" not in w  # nobody waits for a cancelled sub-task
    assert ticket_deps.on_cycle(tree) == set() and ticket_deps.cut(tree) is None


def test_circles_through_parents_are_found_refused_and_cut():
    child_on_parent = [{"id": "T39", "depends_on": ["T38"]}, {"id": "T38"},
                       {"id": "T40", "parent": "T39", "depends_on": ["T39", "T38"]}]
    assert ticket_deps.on_cycle(child_on_parent) == {"T39", "T40"}
    assert ticket_deps.cycle_path(child_on_parent, "T40") == ["T40", "T39", "T40"]
    assert ticket_deps.cut(child_on_parent) == ("T40", "T39", ["T39", "T40", "T39"])
    parent_on_child = [{"id": "T1", "depends_on": ["T2"]}, {"id": "T2", "parent": "T1"}]
    assert ticket_deps.on_cycle(parent_on_child) == {"T2"}  # it inherits the dependency on itself
    assert ticket_deps.cut(parent_on_child) == ("T1", "T2", ["T2", "T2"])
    mixed = [{"id": "T1"}, {"id": "T2", "parent": "T1"}, {"id": "T3", "depends_on": ["T1"]}]
    assert ticket_deps.closes(mixed, "T2", deps=["T3"]) == ["T2", "T3", "T1", "T2"]
    assert ticket_deps.closes(mixed, "T9", deps=["T3"], parent="T1") == ["T9", "T3", "T1", "T9"]  # a new ticket
    assert ticket_deps.closes(mixed, "T9", deps=["T3"]) == [] and ticket_deps.closes(mixed, "T3", deps=["T2"]) == []
    assert ticket_deps.closes(mixed, "T3", parent="T2") == ["T3", "T1", "T2", "T3"]
    assert ticket_deps.closes(mixed, "T1", deps=["T1"]) == ["T1", "T1"]
    mixed[1]["depends_on"] = ["T3"]
    assert ticket_deps.cut(mixed) == ("T2", "T3", ["T1", "T2", "T3", "T1"])  # the one on the ticket created last
    assert ticket_deps.closes(mixed, "T3", deps=["T1"]) == []  # the circle is there already: not this change
    plain = [{"id": "T1", "depends_on": ["T2"]}, {"id": "T2", "depends_on": ["T1"]}, {"id": "T3", "depends_on": ["T1"]}]
    assert ticket_deps.on_cycle(plain) == {"T1", "T2"} and ticket_deps.cut(plain) == ("T1", "T2", ["T1", "T2", "T1"])
    each_others_parent = [{"id": "T1", "parent": "T2"}, {"id": "T2", "parent": "T1"}]
    assert ticket_deps.on_cycle(each_others_parent) == {"T1", "T2"} and ticket_deps.cut(each_others_parent) is None
    done = [{"id": "T1", "depends_on": ["T2"], "status": "cancelled"}, {"id": "T2", "depends_on": ["T1"]}]
    assert ticket_deps.on_cycle(done) == set()  # a cancelled ticket waits for nothing
