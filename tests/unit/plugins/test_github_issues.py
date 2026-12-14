import httpx
import pytest

from app.core import plugins
from app.core.plugins import Run
from app.workspace import github

gh = plugins.get("github_issues").plugin


def run(tmp_path, url="https://github.com/o/r", label="go"):
    return Run({"repo": {"url": url}}, {"label": label}, tmp_path)


def test_labelled_issues_become_tickets(tmp_path, monkeypatch):
    asked = {}

    def get(url, **kw):
        asked.update(url=url, **kw["params"])
        issue = {"number": 7, "title": "Crash", "body": "Boom", "html_url": "https://x/7", "labels": [{"name": "Bug"}]}
        return httpx.Response(200, json=[issue, {**issue, "number": 8, "pull_request": {}},
                                         {**issue, "number": 9, "body": None, "labels": []}])
    monkeypatch.setattr(github.httpx, "get", get)
    got = gh.read(run(tmp_path)).tickets
    assert asked["url"].endswith("/repos/o/r/issues") and (asked["labels"], asked["state"]) == ("go", "open")
    assert [(t.key, t.type) for t in got] == [("7", "bug"), ("9", "task")]
    assert got[0].description == "Boom\n\nGitHub issue: https://x/7"


def test_what_is_missing_is_said(tmp_path, monkeypatch):
    for bad, why in ((run(tmp_path, url=""), "repository"), (run(tmp_path, label=""), "label")):
        with pytest.raises(ValueError, match=why):
            gh.read(bad)
    monkeypatch.setattr(github.httpx, "get", lambda *a, **kw: httpx.Response(404))
    with pytest.raises(RuntimeError, match="404"):
        gh.read(run(tmp_path))
