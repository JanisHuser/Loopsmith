import pytest

from app.agents import base, stubs
from app.core import config, llm

from .workspace_files import FILES

STUB = stubs.Stub("recipes/scale.py:scale", "recipes/scale.py", FILES["recipes/scale.py"],
                  "def scale(grams: float, servings: int) -> float", "def test_scale(): assert scale(200, 6) == 300")


def test_the_leaf_builder_returns_the_body_in_one_call(recipes, monkeypatch):
    calls = []

    def chat(messages, model=None, meter=None, **kw):
        calls.append((messages, model, meter))
        return {"content": "```python\n    return grams * servings / 4\n```"}

    monkeypatch.setattr(llm, "chat", chat)
    leaf = stubs.LeafBuilder(recipes)
    assert leaf.fill(STUB) == "return grams * servings / 4"
    (messages, model, meter), = calls
    system, user = messages[0]["content"], messages[1]["content"]
    assert system.endswith(f"SIGNATURES OF THE SYSTEM:\n{STUB.signatures}") and "one fenced code block" in system
    assert "YOUR STUB (recipes/scale.py:scale)" in user and "test_scale" in user and "LAST TRY" not in user
    assert user.index("ITS TESTS:") < user.index("YOUR STUB") and user.endswith("Write the body of `scale`.")
    assert "one for every assertion of the tests" in system and "LAST fenced" in system
    assert model is None and meter == {"pid": recipes, "role": "leaf:recipes/scale.py:scale"}
    other = stubs.Stub("recipes/scale.py:round", "recipes/scale.py", "def round(): ...", STUB.signatures, "t")
    leaf.fill(other, failure="AssertionError: 299", big=True)
    assert calls[1][0][0]["content"] == system  # the same prefix for every stub of the system
    again = calls[1][0][1]["content"]
    assert "THE GATE'S OUTPUT OF THE LAST TRY:\nAssertionError: 299" in again
    assert again.index("ITS TESTS:") < again.index("LAST TRY") < again.index("YOUR STUB")  # the stub stands last
    assert calls[1][1] == config.model_for("designer")
    monkeypatch.setattr(llm, "chat", lambda *a, **kw: {"content": "I cannot do that."})
    with pytest.raises(ValueError, match="does not parse"):  # no retry here: the ladder's next step is the retry
        leaf.fill(STUB)


def test_the_leaf_and_the_designer_have_their_own_models(monkeypatch):
    monkeypatch.setenv("MODEL_BUILDER", "small")
    monkeypatch.setenv("MODEL_PLANNING", "big")
    assert config.model_for("leaf:recipes/scale.py:scale") == "small"
    assert (config.model_for("designer:recipe-api"), config.model_for("chat-systems")) == ("big", "big")


def test_a_worker_on_a_stub_writes_its_file_only_and_is_told_to_dispute(recipes):
    w = stubs.StubWorker(recipes, STUB, "AssertionError", disputes={"dispute_signature": lambda r: "kept"})
    tb = w.toolbox
    assert w.role == "builder:recipes/scale.py:scale" and w.first_skills() == ["repair-stub"]
    assert "AssertionError" in w.task() and "YOUR STUB" in w.task()
    out = tb.execute("write_file", {"path": "recipes/other.py", "content": "x\n"})[0]
    assert out.startswith("error: not allowed") and "disputed-signature" in out and "disputed-test" in out
    assert "disputed-signature" in tb.offered and "disputed-test" not in tb.offered and "split-ticket" not in tb.offered
    assert "split_ticket" not in tb.names


def test_a_dispute_is_answered_in_the_run_and_only_so_often(recipes):
    asked = []
    w = stubs.StubWorker(recipes, STUB, disputes={"dispute_test": lambda r: asked.append(r) or "changed"})
    ask = w.grants()["dispute_test"]
    assert [ask("line 3 contradicts the docstring") for _ in range(stubs.DISPUTES)] == ["changed"] * stubs.DISPUTES
    assert ask("again").startswith("error: this was reviewed") and len(asked) == stubs.DISPUTES


def test_a_worker_without_anyone_to_answer_gets_no_dispute_tools(recipes, monkeypatch):
    monkeypatch.setattr(base, "run_agent", lambda *a, **kw: {"ok": True})
    assert stubs.StubWorker(recipes, STUB).grants() == {}
