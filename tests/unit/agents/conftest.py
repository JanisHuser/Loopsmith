import pytest

from app.core import store

from .workspace_files import FILES


@pytest.fixture
def recipes(monkeypatch, tmp_path):
    """The id of a project whose workspace holds FILES."""
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    pid = store.create_project("recipes", "a recipe manager")["id"]
    for rel, text in FILES.items():
        f = store.workspace(pid) / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    return pid
