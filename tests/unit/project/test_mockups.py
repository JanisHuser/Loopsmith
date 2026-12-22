import json

import pytest

from app.chat import sessions as chat
from app.project import mockups
from app.core import store
from app.agents import chat as chat_agent
from app.agents import ui_designer

HTML = "<!doctype html><html><body><button>Save</button></body></html>"


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    return store.create_project("shop", "a web shop")["id"]


def test_name_of_is_a_safe_base_name():
    assert mockups.name_of("Login Screen.html") == "login-screen"
    assert mockups.name_of("../../etc/passwd") == "etc-passwd"
    assert mockups.name_of("") == "mockup"


def test_save_writes_html_and_meta_in_docs_mockups(project):
    mk = mockups.save(project, "Login", HTML, title="Login screen", stories="US-1, US-2")
    ws = store.workspace(project)
    assert mk["path"] == "docs/mockups/login.html" and (ws / "docs/mockups/login.html").read_text() == HTML
    meta = json.loads((ws / "docs/mockups/login.json").read_text())
    assert meta == {"title": "Login screen", "stories": ["US-1", "US-2"], "markups": []}
    assert mockups.list_(project) == [{**mockups.list_(project)[0], "name": "login", "title": "Login screen",
                                       "open": 0, "stories": ["US-1", "US-2"]}]


def test_save_rejects_empty_and_oversized_html(project):
    with pytest.raises(ValueError):
        mockups.save(project, "x", "  ")
    with pytest.raises(ValueError):
        mockups.save(project, "x", "a" * (mockups.MAX_HTML + 1))


def test_markups_are_clamped_numbered_and_survive_a_new_version(project):
    mockups.save(project, "login", HTML)
    mk = mockups.set_markups(project, "login", [
        {"x": -1, "y": 0.5, "w": 2, "h": 0.2, "comment": " bigger ", "targets": ['button "Save"'], "status": "weird"},
        {"id": 1, "x": 0.1, "y": 0.1, "comment": "dup id"}])
    a, b = mk["markups"]
    assert (a["id"], a["x"], a["w"], a["comment"], a["status"]) == (1, 0.0, 1.0, "bigger", "open")
    assert b["id"] == 2 and b["w"] == 0 and b["h"] == 0  # a pin
    mockups.save(project, "login", HTML.replace("Save", "Store"))
    assert len(mockups.get(project, "login")["markups"]) == 2


def test_set_markups_needs_an_existing_mockup(project):
    with pytest.raises(FileNotFoundError):
        mockups.set_markups(project, "nope", [])


def test_revision_request_lists_open_markups_with_targets(project):
    mockups.save(project, "login", HTML, title="Login")
    mockups.set_markups(project, "login", [
        {"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.1, "comment": "make it green", "targets": ['button "Save" in form']},
        {"x": 0.5, "y": 0.5, "comment": "already fixed", "status": "done"}])
    text = mockups.revision_request(project, "login", "also a dark theme")
    assert "#1 make it green" in text and 'covers: button "Save" in form' in text
    assert "box from 10%,20% to 40%,30%" in text and "#2" not in text and "also a dark theme" in text


def test_revision_request_needs_something_to_send(project):
    mockups.save(project, "login", HTML)
    with pytest.raises(ValueError):
        mockups.revision_request(project, "login")


def test_agent_tools_save_and_send_markups_to_the_user_for_checking(project):
    mockups.save(project, "login", HTML)
    mockups.set_markups(project, "login", [{"x": 0, "y": 0, "comment": "a"}, {"x": 0, "y": 0, "comment": "b"}])
    saved = []
    hooks = ui_designer.tool_hooks(project, on_save=saved.append)
    assert "OPEN MARKUPS:\n#1 a" in hooks["read_mockup"]("login")
    out = hooks["save_mockup"](name="login", html=HTML.replace("Save", "Store"), resolved="#1")
    assert out == ("saved docs/mockups/login.html (2 line(s) changed; visible changes: text); #1 now wait for the user "
                   "to check them; still open: #2") and saved == ["login"]
    assert [m["status"] for m in mockups.get(project, "login")["markups"]] == ["review", "open"]
    assert "ADDRESSED, WAITING FOR THE USER TO CHECK:\n#1 a" in hooks["read_mockup"]("login")
    assert hooks["save_mockup"](name="x", html="").startswith("error:")
    assert hooks["read_mockup"]("missing").startswith("error:")
    assert "login: login — 1 open markup(s)" in hooks["list_mockups"]()
    assert mockups.list_(project)[0]["review"] == 1


def test_an_identical_save_is_refused(project):
    mockups.save(project, "login", HTML)
    out = ui_designer.tool_hooks(project)["save_mockup"](name="login", html=HTML, resolved="1")
    assert out.startswith("error: this HTML is identical")


GRID = ("<html><head><style>.{c}{{display:grid;gap:8px}}</style></head><body>"
        "<div class='{c}'><h3>sin(x)</h3></div><div class='{c}'><h3>x^2</h3></div></body></html>")


def test_a_class_rename_is_no_visible_change_and_keeps_markups_open(project):
    """What happened in practice: asked for 'one grid for all functions', the model only renamed a CSS class."""
    mockups.save(project, "calc", GRID.format(c="function-card"))
    mark = {"x": 0, "y": 0, "w": 0.5, "h": 0.5, "comment": "one grid for all functions"}
    mockups.set_markups(project, "calc", [mark])
    save = ui_designer.tool_hooks(project)["save_mockup"]
    out = save(name="calc", html=GRID.format(c="function-item"), resolved="#1")
    assert "visible changes: none" in out and "WARNING: nothing the user can see changed" in out
    assert mockups.get(project, "calc")["markups"][0]["status"] == "open"


def test_change_report_sees_text_style_and_structure():
    base = "<style>p{color:red}</style><p>Hi</p>"
    assert mockups.change_report(base, base.replace("red", "blue"))["styles"]
    assert mockups.change_report(base, base.replace("Hi", "Hello"))["text"]
    assert mockups.change_report(base, base + "<canvas></canvas>")["structure"]
    assert mockups.change_report("", base)["visible"]


def test_sent_back_markups_tell_the_designer_its_last_try_missed(project):
    mockups.save(project, "calc", HTML)
    mockups.set_markups(project, "calc", [{"x": 0, "y": 0, "comment": "one plot", "status": "open", "returned": 2}])
    text = mockups.revision_request(project, "calc")
    assert "#1 one plot" in text and "SENT BACK 2x" in text


def test_a_message_without_new_markups_carries_the_ones_waiting_for_a_check(project):
    mockups.save(project, "calc", HTML)
    mockups.set_markups(project, "calc", [{"x": 0, "y": 0, "comment": "one plot", "status": "review"}])
    text = mockups.revision_request(project, "calc", "i don't see the changes")
    assert "Markups you addressed last time (I have not accepted them yet):\n#1 one plot" in text


def test_versions_are_the_git_history_of_the_html(project):
    mockups.save(project, "calc", HTML)
    mockups.save(project, "calc", HTML.replace("Save", "Store"))
    vs = mockups.versions(project, "calc")
    assert len(vs) == 2 and vs[0]["subject"] == "mockup: calc"
    assert "Store" in mockups.version_html(project, "calc", vs[0]["ref"])
    assert "Save" in mockups.version_html(project, "calc", vs[1]["ref"])
    assert mockups.versions(project, "missing") == []


def test_context_and_build_request(project):
    assert mockups.context(project) == ""
    mockups.save(project, "cart", HTML, title="Cart", stories="US-3")
    assert "- docs/mockups/cart.html: Cart (US-3)" in mockups.context(project)
    assert "docs/mockups/cart.html" in mockups.build_request(project, "cart")


def test_delete_removes_both_files(project):
    mockups.save(project, "cart", HTML)
    mockups.delete(project, "cart")
    assert mockups.list_(project) == []


def test_mockup_chat_mode_has_designer_tools_and_binds_its_session(project):
    s = store.create_session(project, "mockup")
    turn: dict = {}
    tb = chat_agent.CHATS["mockup"](project, turn).toolbox
    names = [x["function"]["name"] for x in tb.schemas]
    assert {"save_mockup", "read_mockup", "list_mockups"} <= set(names) and "write_file" not in names
    tb.execute("save_mockup", {"name": "home", "html": HTML})
    assert turn["mockup"] == "home"
    s["mockup"] = turn["mockup"]  # what _turn does when the turn ends
    store.save_session(project, s)
    assert chat.find_mockup_session(project, "home")["id"] == s["id"]
    assert chat.mockup_session(project, "home")["id"] == s["id"]
    other = chat.mockup_session(project, "cart")
    assert other["id"] != s["id"] and other["mockup"] == "cart"
