import pytest

from app.agents import verifier
from app.agents.verifier import Verifier
from app.core import store


@pytest.fixture
def pid(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    monkeypatch.setattr(store, "emit", lambda *a, **k: None)
    return store.create_project("recipes", "test")["id"]


def test_a_check_that_runs_no_acceptance_test_is_not_registered(pid):
    """REQ-1's locked check was `echo "... acceptance tests are properly structured ..."`: it passed whatever the code
    did, and the feature's tickets were held to nothing."""
    v = Verifier(pid, {"id": "REQ-1", "title": "Recipes"})
    out = v.register_check("REQ-1", 'echo "REQ-1 acceptance tests are properly structured"')
    assert out.startswith("error: not registered") and "runs echo and no test" in out
    assert "node --test" in out and not v.registered  # what to register instead
    out = v.register_check("REQ-1", "node --test .loopsmith/acceptance/req_1.test.mjs")
    assert "does not exist" in out and "write_file" in out and not v.registered
    test = store.workspace(pid) / ".loopsmith" / "acceptance" / "req_1.test.mjs"
    test.parent.mkdir(parents=True, exist_ok=True)
    test.write_text("// test\n")
    assert v.register_check("REQ-1", "cd /workspace && node --test .loopsmith/acceptance/req_1.test.mjs").startswith(
        "check registered")
    assert v.registered["command"].endswith("req_1.test.mjs")


def test_hollow_names_what_a_check_lacks(tmp_path):
    assert "no test" in verifier.hollow("true") and "no test" in verifier.hollow("cd /workspace && echo ok; ls")
    assert not verifier.hollow("python -m pytest -q .loopsmith/acceptance/test_req_2.py::test_list")  # no ws: by name
    assert not verifier.hollow("cd /workspace && bash req_1.sh") and not verifier.hollow("npm test")
    assert "does not exist" in verifier.hollow("bash .loopsmith/acceptance/req_2.sh", tmp_path)
    dotted = verifier.hollow("cd /workspace && python3 -m pytest -q .loopsmith/acceptance/req_4.test.py")
    assert "cannot import req_4.test.py" in dotted and ".loopsmith/acceptance/test_req_4.py" in dotted
    assert not verifier.hollow("node --test .loopsmith/acceptance/req_4.test.mjs")
