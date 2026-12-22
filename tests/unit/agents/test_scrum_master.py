
import pytest

from app.agents import base
from app.agents.scrum_master import ScrumMaster
from app.core import store
from app.project import feature_plan, tickets


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("scrum", "test")
    p["requirements"] = [{"id": "REQ-1", "title": "Add", "description": "", "acceptance_criteria": ["2+3=5"],
                          "verification": "automated", "priority": "must"}]
    p["plan"] = {"stack": "py", "contract": "calc.py", "tasks": [
        {"title": "Skeleton", "details": "cli", "requirements": [], "feature": "F0"},
        {"title": "Addition", "details": "add", "requirements": ["REQ-1"], "feature": "F1"}],
        "features": [{"id": "F1", "goal": "Add", "requirements": ["REQ-1"]}]}
    feature_plan.normalize(p["plan"], ["REQ-1"])
    store.save(p)
    return p["id"]


def test_scrum_master_tickets_are_stored(project, monkeypatch):
    seen = {}

    def agent(pid, role, system, task, tb, **kw):
        seen.update(role=role, task=task, tools=[s["function"]["name"] for s in tb.schemas])
        out, _ = tb.execute("create_ticket", {"title": "Parse args", "type": "story", "description": "argv",
                                              "requirements": ["REQ-1"]})
        tb.execute("create_ticket", {"title": "Add", "type": "story", "description": "a+b",
                                     "depends_on": [out.split()[-1]]})
        return {"result": "planned"}

    monkeypatch.setattr(base, "run_agent", agent)
    p = store.load(project)
    ids = ScrumMaster(project, p["plan"]["features"][1]).plan()
    t = store.load(project)["tickets"]
    assert ids == ["TKT-1", "TKT-2"] and t[1]["depends_on"] == ["TKT-1"] and t[0]["feature"] == "F1"
    assert seen["role"] == "scrum:F1" and "create_ticket" in seen["tools"]
    assert "PLANNED TASK T2: Addition: add (REQ-1)" in seen["task"] and "LATER FEATURES" in seen["task"]
    assert "USER STORIES OF THIS FEATURE:" in seen["task"] and "REQUIREMENTS OF THIS FEATURE" in seen["task"]


def test_dependencies_must_exist_and_only_direct_ones_are_kept(project, monkeypatch):
    outs = []

    def agent(pid, role, system, task, tb, **kw):
        assert "DEPENDENCIES ARE MANDATORY" in system and "DIRECT prerequisites" in system
        for args in ({"title": "a"}, {"title": "b", "depends_on": ["TKT-1"]},
                     {"title": "c", "depends_on": ["TKT-1", "TKT-2"]}, {"title": "d", "depends_on": ["TKT-9"]}):
            outs.append(tb.execute("create_ticket", {"type": "task", "description": "x", **args})[0])
        return {"result": "planned"}

    monkeypatch.setattr(base, "run_agent", agent)
    ScrumMaster(project, store.load(project)["plan"]["features"][1]).plan()
    assert outs[2] == ("created TKT-3, depends on TKT-2 (dropped indirect dependencies TKT-1: they come through "
                       "the others)")
    assert outs[3].startswith("error: depends_on names unknown tickets TKT-9")
    assert [t["depends_on"] for t in store.load(project)["tickets"]] == [[], ["TKT-1"], ["TKT-2"]]


def test_without_tickets_the_planned_tasks_become_tickets(project, monkeypatch):
    monkeypatch.setattr(base, "run_agent", lambda *a, **k: {"result": "confused"})
    p = store.load(project)
    ScrumMaster(project, p["plan"]["features"][0]).plan()
    ScrumMaster(project, p["plan"]["features"][1]).plan()
    t = store.load(project)["tickets"]
    assert [(x["feature"], x["type"], x["title"]) for x in t] == [("F0", "task", "Skeleton"),
                                                                 ("F1", "story", "Addition")]
    assert t[1]["depends_on"] == [] and t[0]["depends_on"] == []  # one planned task per feature: nothing to chain


def test_scrum_master_builds_a_ticket_tree(project, monkeypatch):
    def agent(pid, role, system, task, tb, **kw):
        assert "Big work becomes a tree" in system
        top = tb.execute("create_ticket", {"title": "Calculator", "type": "story", "description": "all of it"})[0]
        mid = tb.execute("create_ticket", {"title": "Parser", "type": "task", "description": "p",
                                           "parent": top.split()[1]})[0]
        low = tb.execute("create_ticket", {"title": "Tokens", "type": "chore", "description": "t",
                                           "parent": mid.split()[1], "depends_on": [mid.split()[1]]})[0]
        said.append(low)  # the recipe manager's planner gave sub-tasks their parent as a dependency: a deadlock
        assert tb.execute("create_ticket", {"title": "x", "type": "task", "description": "x",
                                            "parent": "TKT-99"})[0].startswith("error: parent TKT-99")
        return {"result": "planned"}

    said: list[str] = []
    monkeypatch.setattr(base, "run_agent", agent)
    ScrumMaster(project, store.load(project)["plan"]["features"][1]).plan()
    t = store.load(project)["tickets"]
    assert [(x["id"], x["parent"]) for x in t] == [("TKT-1", ""), ("TKT-2", "TKT-1"), ("TKT-3", "TKT-2")]
    assert t[2]["depends_on"] == [] and "not on TKT-2: a sub-task never waits for its parent" in said[0]


def test_a_ticket_is_created_once(project, monkeypatch):
    outs = []

    def agent(pid, role, system, task, tb, **kw):
        assert "Each piece of work is ONE ticket" in system
        outs.append(tb.execute("create_ticket", {"title": "Vendor API endpoints", "type": "task"})[0])
        top = tb.execute("create_ticket", {"title": "Vendors", "type": "story"})[0].split()[1]
        outs.append(tb.execute("create_ticket", {"title": "vendor API  endpoints.", "type": "task",
                                                 "parent": top})[0])
        return {"result": "planned"}

    monkeypatch.setattr(base, "run_agent", agent)
    ScrumMaster(project, store.load(project)["plan"]["features"][1]).plan()
    assert outs[1].startswith('error: TKT-1 already is "Vendor API endpoints" in F1') and "depends_on" in outs[1]
    assert [t["title"] for t in store.load(project)["tickets"]] == ["Vendor API endpoints", "Vendors"]


def test_an_imported_repository_is_planned_as_existing_code(project, monkeypatch):
    seen = {}
    monkeypatch.setattr(base, "run_agent", lambda pid, role, system, task, tb, **kw: seen.update(task=task)
                        or {"result": "x"})
    p = store.load(project)
    ScrumMaster(project, p["plan"]["features"][0]).plan()
    assert "EXISTING CODEBASE" not in seen["task"] and "skeleton of the whole system" in seen["task"]
    p["repo"]["mode"] = "clone"
    store.save(p)
    ScrumMaster(project, p["plan"]["features"][0]).plan()
    assert "EXISTING CODEBASE" in seen["task"] and "inside the existing architecture" in seen["task"]
    assert "ARCHITECTURE IS FIXED" in seen["task"]
    p["repo"]["mode"] = "fork"
    store.save(p)
    ScrumMaster(project, p["plan"]["features"][0]).plan()
    assert "ARCHITECTURE IS FIXED" in seen["task"]


def test_every_ticket_names_a_user_story_of_its_feature(project, monkeypatch):
    p = store.load(project)
    p["stories"] = [{"id": "US-1", "title": "Adding", "requirements": ["REQ-1"]},
                    {"id": "US-2", "title": "Other", "requirements": []}]
    p["plan"]["features"][1]["stories"] = ["US-1"]
    store.save(p)
    outs, seen = [], {}

    def agent(pid, role, system, task, tb, **kw):
        seen.update(system=system, task=task)
        for args in ({"title": "a"}, {"title": "b", "story": "US-2"}, {"title": "c", "story": "us-1"},
                     {"title": "d", "parent": "TKT-1"}):
            outs.append(tb.execute("create_ticket", {"type": "task", "description": "x", **args})[0])
        return {"result": "planned"}

    monkeypatch.setattr(base, "run_agent", agent)
    ScrumMaster(project, store.load(project)["plan"]["features"][1]).plan()
    assert "EVERY TICKET BELONGS TO A USER STORY" in seen["system"]
    assert "PLANNED TASK T2: Addition: add (REQ-1) · story US-1" in seen["task"]
    assert outs[0].startswith("error: story is missing") and "one of US-1" in outs[0]
    assert outs[1].startswith("error: US-2 is not a user story of this feature")
    assert outs[2] == "created TKT-1 for US-1" and outs[3] == "created TKT-2 under TKT-1 for US-1"
    assert [t["story"] for t in store.load(project)["tickets"]] == ["US-1", "US-1"]


def two_criteria(project):
    p = store.load(project)
    p["requirements"][0]["acceptance_criteria"] = ["2+3=5", "-2+5=3"]
    store.save(p)
    return store.load(project)["plan"]["features"][1]


def leaf(title, crit, **kw):
    return {"title": title, "type": "story", "description": "d", "requirements": ["REQ-1"], "criteria": crit,
            "files": ["calc.py"], "interface": "add(a, b) -> int", "done_when": ["tests/test_calc.py::test_add"], **kw}


def warnings(project):
    return [e["text"] for e in store.read_events(project, 0)[0] if e.get("kind") == "warn"]


def test_create_ticket_refuses_leaves_that_are_too_big_or_unspecified(project, monkeypatch):
    outs, seen = [], {}

    def agent(pid, role, system, task, tb, **kw):
        seen.update(system=system, task=task)
        for args in (leaf("Add", ["REQ-1.9"]), leaf("Add", ["REQ-1.1"], files=["a.py", "b.py", "c.py", "d.py"]),
                     leaf("Add", ["REQ-1.1"], done_when=""), leaf("Add and subtract", ["REQ-1.1"]),
                     leaf("Add", ["REQ-1.1"], files=""), {"title": "Group", "type": "story", "description": "g"},
                     leaf("Add", ["REQ-1.1"], files="calc.py, tests/test_calc.py, tests/conftest.py", parent="TKT-1"),
                     leaf("Signs", ["req-1.2"], parent="TKT-2")):
            outs.append(tb.execute("create_ticket", args)[0])
        return {"result": "planned"}

    monkeypatch.setattr(base, "run_agent", agent)
    ScrumMaster(project, two_criteria(project)).plan()
    assert "LEAVES ARE THE WORK" in seen["system"] and "EXACTLY ONE LEAF" in seen["system"]
    assert ("CRITERIA THIS FEATURE DELIVERS (each in exactly one leaf):\n- REQ-1.1: 2+3=5\n- REQ-1.2: -2+5=3"
            in seen["task"])
    assert "Leaf limits: at most 3 criteria, at most 3 files (tests not counted), done_when tests named path::name" \
        in seen["task"]
    assert outs[0] == ("error: REQ-1.9 is not a criterion of F1: criteria are ids of this feature's criteria "
                       "(REQ-1.1, REQ-1.2)")
    assert outs[1].startswith('error: "Add" is not a valid leaf:\n- split it: 4 files') and "parent=" in outs[1]
    assert "- name done_when" in outs[2] and "- split it: the title" in outs[3]
    assert outs[4].startswith("error: criteria belong to a leaf")
    assert outs[5] == "created TKT-1" and outs[6] == "created TKT-2 under TKT-1"
    assert outs[7].startswith("error: TKT-2 is a leaf (it names files)")
    t = store.load(project)["tickets"][1]
    assert t["criteria"] == ["REQ-1.1"] and t["files"] == ["calc.py", "tests/test_calc.py", "tests/conftest.py"]
    assert t["interface"] == "add(a, b) -> int" and t["done_when"] == ["tests/test_calc.py::test_add"]


def test_a_missing_criterion_gets_one_more_run(project, monkeypatch):
    tasks = []

    def agent(pid, role, system, task, tb, **kw):
        tasks.append(task)
        if len(tasks) == 1:
            tb.execute("create_ticket", leaf("Add", ["REQ-1.1"]))
        else:
            assert "TKT-1 [backlog]" in task  # it sees what it created
            tb.execute("create_ticket", leaf("Negatives", ["REQ-1.2"], depends_on="TKT-1"))
        return {"result": "planned"}

    monkeypatch.setattr(base, "run_agent", agent)
    ids = ScrumMaster(project, two_criteria(project)).plan()
    assert len(tasks) == 2 and ids == ["TKT-1", "TKT-2"]
    assert tasks[1].startswith("COVERAGE CHECK: no leaf delivers REQ-1.2. Create the missing leaves now")
    assert warnings(project) == []


def test_the_coverage_retry_is_bounded_and_doubles_are_warned(project, monkeypatch):
    tasks = []

    def agent(pid, role, system, task, tb, **kw):
        tasks.append(task)
        if len(tasks) == 1:
            tb.execute("create_ticket", leaf("Add", ["REQ-1.1"]))
            tb.execute("create_ticket", leaf("Add again", ["REQ-1.1"]))
        return {"result": "planned"}

    monkeypatch.setattr(base, "run_agent", agent)
    ScrumMaster(project, two_criteria(project)).plan()
    assert len(tasks) == 2 and "REQ-1.1 is delivered by TKT-1, TKT-2: TKT-1 keeps it" in tasks[1]
    assert warnings(project) == ["No leaf of F1 delivers REQ-1.2", "REQ-1.1 is delivered by TKT-1, TKT-2 in F1: "
                                                                   "TKT-1 keeps it"]


def test_only_doubles_get_a_warning_and_no_second_run(project, monkeypatch):
    tasks = []

    def agent(pid, role, system, task, tb, **kw):
        tasks.append(task)
        tb.execute("create_ticket", leaf("Add", ["REQ-1.1"]))
        tb.execute("create_ticket", leaf("Add again", ["REQ-1.1"]))
        return {"result": "planned"}

    monkeypatch.setattr(base, "run_agent", agent)
    ScrumMaster(project, store.load(project)["plan"]["features"][1]).plan()
    assert len(tasks) == 1 and warnings(project) == ["REQ-1.1 is delivered by TKT-1, TKT-2 in F1: TKT-1 keeps it"]


def test_old_style_plans_and_the_architecture_skip_coverage(project, monkeypatch):
    tasks = []

    def agent(pid, role, system, task, tb, **kw):
        tasks.append(task)
        tb.execute("create_ticket", {"title": f"Work {len(tasks)}", "type": "task", "description": "x"})
        return {"result": "planned"}

    monkeypatch.setattr(base, "run_agent", agent)
    f0, f1 = store.load(project)["plan"]["features"]
    ScrumMaster(project, f0).plan()
    assert len(tasks) == 1 and warnings(project) == []
    ScrumMaster(project, f1).plan()
    assert len(tasks) == 2 and len(warnings(project)) == 1 and "without spec'd leaves" in warnings(project)[0]


def test_two_features_planned_side_by_side_never_make_the_same_ticket(project, monkeypatch):
    """create_ticket numbers the ticket from the project as loaded: between that load and the save nobody adds one."""
    import threading
    made, others = [], []
    add = tickets.add

    def slow_add(p, *a, **k):
        if not others:  # another lane creates a ticket while this one is in the middle of its own
            t = threading.Thread(target=lambda: made.append(store.mutate(
                project, lambda q: add(q, "F0", "the other lane's ticket")["id"])))
            others.append(t)
            t.start()
            t.join(0.3)
        return add(p, *a, **k)

    monkeypatch.setattr(tickets, "add", slow_add)

    def agent(pid, role, system, task, tb, **kw):
        made.append(tb.execute("create_ticket", {"title": "Vendors", "type": "task"})[0].split()[1])
        return {"result": "planned"}

    monkeypatch.setattr(base, "run_agent", agent)
    ScrumMaster(project, store.load(project)["plan"]["features"][1]).plan()
    others[0].join(5)
    assert len(set(made)) == 2
    assert sorted(t["title"] for t in store.load(project)["tickets"]) == ["Vendors", "the other lane's ticket"]


def test_a_leaf_that_would_create_a_second_module_of_a_name_is_refused_once(project, monkeypatch):
    """The recipe manager's TKT-23 was given src/app/models/recipe.py beside src/models/recipe.py."""
    ws = store.workspace(project)
    (ws / "src" / "models").mkdir(parents=True)
    (ws / "src" / "models" / "recipe.py").write_text("class Recipe: ...\n")
    outs = []

    def agent(pid, role, system, task, tb, **kw):
        twin = leaf("Filter recipes", ["REQ-1.1"], files=["src/app/models/recipe.py"])
        for args in (twin, twin, leaf("Sign", ["REQ-1.2"], files=["src/models/recipe.py"]),
                     leaf("List recipes", [], files=["lib/recipe.py"], requirements=[])):
            outs.append(tb.execute("create_ticket", args)[0])
        return {"result": "planned"}

    monkeypatch.setattr(base, "run_agent", agent)
    ScrumMaster(project, two_criteria(project)).plan()
    assert outs[0].startswith("error: src/app/models/recipe.py would be a second module named like "
                              "src/models/recipe.py") and "Name that file in `files` instead" in outs[0]
    assert outs[1] == "created TKT-1" and outs[2] == "created TKT-2"  # meant; and the existing file is no twin
    assert outs[3].startswith("error: lib/recipe.py would be a second module named like")
    assert "src/app/models/recipe.py" in outs[3]  # the one another ticket of the feature creates


def test_a_leaf_with_code_outside_the_source_tree_is_refused_once(project, monkeypatch):
    """The recipe manager's F6 was planned into recipes/, sync/, db/ and auth/ beside the app in src/app/."""
    ws = store.workspace(project)
    for d in ("api", "db"):
        (ws / "src" / "app" / d).mkdir(parents=True)
        for n in ("a", "b"):
            (ws / "src" / "app" / d / f"{n}.py").write_text("x = 1\n")
    outs = []

    def agent(pid, role, system, task, tb, **kw):
        stray = leaf("Import a page", ["REQ-1.1"], files=["recipes/import_service.py"])
        for args in (stray, leaf("Import a page", ["REQ-1.1"], files=["src/app/services/import_service.py"]),
                     leaf("Sync", ["REQ-1.2"], files=["sync/cloud.py"]),
                     leaf("Sync", ["REQ-1.2"], files=["sync/cloud.py"])):
            outs.append(tb.execute("create_ticket", args)[0])
        return {"result": "planned"}

    monkeypatch.setattr(base, "run_agent", agent)
    ScrumMaster(project, two_criteria(project)).plan()
    assert outs[0].startswith("error: recipes/import_service.py would start `recipes/`") and "src/app/" in outs[0]
    assert "create the ticket again as it is" in outs[0] and outs[1] == "created TKT-1"
    assert outs[2].startswith("error: sync/cloud.py would start `sync/`") and outs[3] == "created TKT-2"  # meant
