import sys

import pytest

from app.core import config, plugins, store
from app.core.plugins import Run
from app.workspace import github

cg = plugins.get("companygraph").plugin
graph, instance, reading, writing = (sys.modules[f"loopsmith_plugin_companygraph.{m}"]
                                     for m in ("graph", "instance", "reading", "writing"))

ID = "01a12b01-39b2-7ea6-994a-d246d4ab{:04d}"


def page(n, name, tagline="t", body="", **fields):
    front = "".join(f"{k.replace('_', '-')}:" + ("".join(f"\n  - {x}" for x in v) if isinstance(v, list) else f" {v}")
                    + "\n" for k, v in {"id": ID.format(n), **fields}.items())
    return f"---\n{front}---\n\n# {name}\n\n> {tagline}\n{body}"


def applies(*rows):
    return "\n## Applies to\n\n| Type | Entity |\n| --- | --- |\n" + "".join(f"| {t} | {e} |\n" for t, e in rows)


FILES = {
    "README.md": "# not an entity",
    "products/shop.md": page(1, "Shop"), "products/desk.md": page(2, "Desk"),
    "features/pay.md": page(3, "Pay", products=["Shop"], concepts=["Invoice"]),
    "concepts/invoice.md": page(4, "Invoice", "A demand for money."),
    "concepts/unused.md": page(5, "Unused"),
    "requirements/copy.md": page(6, "Copy is exact", "A copy matches.", "\n## Why\n\nBooks must\nagree.\n\n"
                                 "## Fit criterion\n\nEvery line of the copy\nmatches.\n" + applies(("feature", "Pay")),
                                 kind="quality", modality="may", follows=["Keep books"]),
    "requirements/desk.md": page(7, "Desk opens", body="\n## Fit criterion\n\nOpens.\n" + applies(("product", "Desk")),
                                 kind="functional", modality="must"),
    "requirements/step.md": page(8, "Says why", body="\n## Fit criterion\n\n- One.\n- Two.\n"
                                 + applies(("use-case", "Pay a bill")), kind="functional", modality="should"),
    "use-cases/pay.md": page(9, "Pay a bill", "The payer has paid.", """
## Main success scenario

| Step | Actor | Action |
| --- | --- | --- |
| 1 | Payer | Pays \\| confirms |

## Extensions

| Step | Condition | Handling |
| --- | --- | --- |
| 1a | No money | The bill stays open |

## Minimal guarantees

- Nobody pays twice.

## Success guarantees

- The bill is closed.
""", primary_actor="Payer", features=["Pay"]),
    "rules/books.md": page(10, "Keep books", "Every payment is recorded.", modality="must"),
    "rules/internal.md": page(11, "Review first", "A change is reviewed.", modality="must"),
    "decisions/2026-a.md": page(12, "We use cards", "We take cards.", "\n## Alternatives\n\n| Option | Why not |\n"
                                "| --- | --- |\n| Cash | slow |\n\n## Bears on\n\n| Type | Entity |\n| --- | --- |\n"
                                "| feature | Pay |\n", status="Standing", supersedes=["We use cash"]),
    "decisions/2025-b.md": page(13, "We use cash", body="\n## Bears on\n\n| Type | Entity |\n| --- | --- |\n"
                                "| feature | Pay |\n"),
}


@pytest.fixture
def root(tmp_path):
    for rel, text in FILES.items():
        f = tmp_path / "cg/model" / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    return tmp_path / "cg"


def run(root, project=None, **options):
    return Run(project or {}, {"instance": str(root), "product": "", **options}, root.parent)


def test_parse_reads_an_entity():
    p = graph.parse(FILES["use-cases/pay.md"], "use-cases/pay.md")
    assert (p.type, p.name, p.tagline, p.key) == ("use-cases", "Pay a bill", "The payer has paid.", ID.format(9))
    assert p.many("features") == ["Pay"] and p.rows("Main success scenario")[0]["Action"] == "Pays | confirms"
    assert graph.parse("# no front", "x/y.md") is None and graph.parse("---\na: b\n---\ntext", "x/y.md") is None


def test_a_heading_in_fenced_code_is_text():
    p = graph.parse("---\nid: x\n---\n# A\n\n## S\n\n```\n## not one\n```\n", "a/b.md")
    assert list(p.sections) == ["S"]


def test_the_whole_instance_becomes_requirements_and_stories(root):
    got = cg.read(run(root))
    by = {r.title: r for r in got.requirements}
    assert set(by) == {"Copy is exact", "Desk opens", "Says why", "Pay a bill"}
    copy = by["Copy is exact"]
    assert (copy.kind, copy.priority, copy.acceptance_criteria) == ("non_functional", "could",
                                                                    ["Every line of the copy matches."])
    assert copy.description == "A copy matches.\n\nBooks must agree."
    assert by["Says why"].acceptance_criteria == ["One.", "Two."]
    assert by["Pay a bill"].acceptance_criteria == ["The bill is closed.", "However it ends: Nobody pays twice."]
    s = got.stories[0]
    assert (s.as_a, s.i_want, s.so_that) == ("Payer", "pay a bill", "The payer has paid.")
    assert s.requirements == [by["Pay a bill"].key, by["Says why"].key]
    assert s.edge_cases == ["No money: The bill stays open"]


def test_only_one_products_part(root):
    assert "Desk opens" not in {r.title for r in cg.read(run(root, product="Shop")).requirements}
    assert [r.title for r in cg.read(run(root, product="Desk")).requirements] == ["Desk opens"]
    with pytest.raises(ValueError, match="Desk, Shop"):
        cg.read(run(root, product="Nope"))


def test_a_use_case_brings_those_it_includes(root):
    (root / "model/use-cases/find.md").write_text(page(20, "Find a bill", includes=["Pay a bill"]))
    f = root / "model/use-cases/pay.md"
    f.write_text(f.read_text().replace("features:", "includes:\n  - Find a bill\nfeatures:"))  # a circle must end
    by = {s.title: s for s in cg.read(run(root, product="Shop")).stories}
    assert set(by) == {"Pay a bill", "Find a bill"} and by["Pay a bill"].depends_on == [by["Find a bill"].key]


def test_the_context_is_what_stands_behind_the_product(root):
    text = cg.context(run(root, product="Shop"), "builder")
    assert "Every payment is recorded." in text and "A change is reviewed." not in text
    assert "We use cards (Standing): We take cards. Rejected: Cash." in text and "We use cash" not in text
    assert "Invoice: A demand" in text and "Unused" not in text
    assert cg.context(run(root, product="Desk"), "builder") == ""


def test_no_instance(tmp_path):
    with pytest.raises(ValueError, match="no model/ folder"):
        cg.read(run(tmp_path / "none"))
    assert cg.context(run(tmp_path / "none"), "builder") == ""


def test_links_out_of_the_instance_are_not_read(root, tmp_path):
    (tmp_path / "secret.md").write_text(page(99, "Secret", body="\n## Fit criterion\n\nx\n"))
    (root / "model/requirements/secret.md").symlink_to(tmp_path / "secret.md")
    assert all(p.name != "Secret" for p in graph.read(root))


def test_a_remote_instance_is_fetched_on_import_and_kept_when_that_fails(root, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data", raising=False)
    url = "https://example.invalid/model"

    def clone(u, dest):
        assert u == url
        (dest / "model/requirements").mkdir(parents=True)
        (dest / "model/requirements/a.md").write_text(FILES["requirements/desk.md"])
    remote = Run({}, {"instance": url, "product": ""}, tmp_path)
    assert cg.context(remote, "builder") == ""  # agents never wait for the network
    monkeypatch.setattr(github, "clone", clone)
    assert len(cg.read(remote).requirements) == 1

    def fail(u, dest):
        raise RuntimeError("offline")
    monkeypatch.setattr(github, "clone", fail)
    with pytest.raises(RuntimeError):
        cg.read(remote)
    assert instance.locate(url, tmp_path) is not None


# ---- the export
@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path / "projects", raising=False)
    p = store.create_project("Calc", "Adds numbers.")
    test = store.workspace(p["id"]) / ".loopsmith/acceptance/test_req_1.py"
    test.write_text("def test(): pass")
    store.git_commit(p["id"], "checks")
    base = {"description": "", "acceptance_criteria": ["works"], "kind": "functional", "priority": "could"}
    passed = {"passed": True, "check": {"passed": True}}
    p.update(stories=[{"id": "US-1", "requirements": ["REQ-1"], "story": {"so_that": "books agree"}}], requirements=[
        {**base, "id": "REQ-1", "title": "Adds | sums", "result": passed,
         "source": {"plugin": "x", "key": ID.format(1)},
         "check": {"command": "python3 -m pytest -q .loopsmith/acceptance/test_req_1.py"}},
        {**base, "id": "REQ-2", "title": "Adds, sums", "result": {"passed": True, "check": None}},
        {**base, "id": "REQ-3", "title": "Stops", "result": {"passed": False, "outcome": "FAIL"}}])
    p["repo"]["url"] = "https://github.com/o/r.git"
    return p


def export(p, published=True):
    from app.workspace import branches
    ws = store.workspace(p["id"])
    files = cg.write(Run(p, {"product": ""}, ws, branches.head(ws), published))
    return files, {f.split("/")[-1]: graph.parse(t, f.removeprefix("model/")) for f, t in files.items()}, ws


def test_a_passed_check_is_verified_with_a_link_to_its_test(project):
    _, pages, _ = export(project)
    r = pages["adds-sums.md"]
    assert (r.key, r.text("realization"), r.text("modality")) == (ID.format(1), "Verified", "may")
    assert r.text("source-id") == "REQ-1" and r.prose("Why") == "books agree"
    url = r.rows("Evidence")[0]["URL"]
    assert url.startswith("https://github.com/o/r/blob/") and url.endswith("/.loopsmith/acceptance/test_req_1.py")
    assert pages["adds-sums-req-2.md"].text("realization") == "Passed"  # a review alone
    assert pages["stops.md"].text("realization") == "Open"


def test_no_evidence_is_claimed_that_nobody_can_open(project):
    for change in ({"published": False}, {}):
        if not change:
            project["repo"]["url"] = "git@example.com:r.git"
        r = export(project, **change)[1]["adds-sums.md"]
        assert r.text("realization") == "Passed" and "Evidence" not in r.sections


def test_writing_again_keeps_every_id(project):
    files, _, ws = export(project)
    for rel, text in files.items():
        f = ws / cg.folder / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    assert export(project)[0] == files


def test_uuid7():
    assert len({writing.uuid7() for _ in range(50)}) == 50 and writing._UUID7.match(writing.uuid7())
