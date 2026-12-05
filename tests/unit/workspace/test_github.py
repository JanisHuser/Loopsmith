import pytest

from app.core import config
from app.workspace import github


@pytest.mark.parametrize("name, expected", [
    ("graphing-calculator", "loopsmith-graphing-calculator"),
    ("  calc  ", "loopsmith-calc"),
    ("loopsmith-calc", "loopsmith-calc"),      # already prefixed: not doubled
    ("Loopsmith-Calc", "Loopsmith-Calc"),
    ("loopsmith", "loopsmith"),
    ("loopsmithy", "loopsmith-loopsmithy"),     # only the whole word counts as the prefix
    ("", "loopsmith"),
])
def test_repo_name_is_prefixed(name, expected):
    assert github.repo_name(name) == expected


def test_create_repo_sends_the_prefixed_name(monkeypatch):
    sent = {}

    class Resp:
        def __init__(self, code, data):
            self.status_code, self._data, self.text = code, data, ""

        def json(self):
            return self._data

    monkeypatch.setattr(config, "GITHUB_TOKEN", "t", raising=False)
    monkeypatch.setattr(config, "GITHUB_OWNER", "", raising=False)
    monkeypatch.setattr(github.httpx, "get", lambda *a, **k: Resp(200, {"login": "me"}))

    def post(url, **kw):
        sent.update(kw["json"])
        return Resp(201, {"clone_url": f"https://github.com/me/{kw['json']['name']}.git"})

    monkeypatch.setattr(github.httpx, "post", post)
    assert github.create_repo("calc") == "https://github.com/me/loopsmith-calc.git"
    assert sent["name"] == "loopsmith-calc"


class _Resp:
    def __init__(self, code, data):
        self.status_code, self._data, self.text = code, data, ""

    def json(self):
        return self._data


@pytest.fixture
def gh(monkeypatch):
    """A fake GitHub: `repos` holds existing owner/name, `created` records POSTs."""
    state = {"repos": set(), "created": []}
    monkeypatch.setattr(config, "GITHUB_TOKEN", "t", raising=False)
    monkeypatch.setattr(config, "GITHUB_OWNER", "", raising=False)

    def get(url, **kw):
        if url.endswith("/user"):
            return _Resp(200, {"login": "me"})
        full = url.split("/repos/")[1]
        return _Resp(200, {"clone_url": f"https://github.com/{full}.git"}) if full in state["repos"] else _Resp(404, {})

    def post(url, **kw):
        owner = "me" if url.endswith("/user/repos") else url.split("/orgs/")[1].split("/")[0]
        state["created"].append((owner, kw["json"]["name"], kw["json"]["private"]))
        state["repos"].add(f"{owner}/{kw['json']['name']}")
        return _Resp(201, {"clone_url": f"https://github.com/{owner}/{kw['json']['name']}.git"})

    monkeypatch.setattr(github.httpx, "get", get)
    monkeypatch.setattr(github.httpx, "post", post)
    return state


def test_ensure_repo_creates_a_missing_repo(gh):
    assert github.ensure_repo("calc", private=False) == ("https://github.com/me/loopsmith-calc.git", True)
    assert gh["created"] == [("me", "loopsmith-calc", False)]


def test_ensure_repo_reuses_an_existing_repo(gh):
    gh["repos"].add("me/loopsmith-calc")
    assert github.ensure_repo("calc") == ("https://github.com/me/loopsmith-calc.git", False)
    assert gh["created"] == []


def test_ensure_repo_creates_under_the_configured_organisation(gh, monkeypatch):
    monkeypatch.setattr(config, "GITHUB_OWNER", "acme", raising=False)
    assert github.ensure_repo("calc")[0] == "https://github.com/acme/loopsmith-calc.git"
    assert gh["created"] == [("acme", "loopsmith-calc", True)]


def test_ensure_repo_needs_a_token(monkeypatch):
    monkeypatch.setattr(config, "GITHUB_TOKEN", "", raising=False)
    with pytest.raises(RuntimeError, match="token"):
        github.ensure_repo("calc")


def test_push_or_create_recreates_a_deleted_repo(gh, monkeypatch, tmp_path):
    pushes = iter([(128, "remote: Repository not found."), (0, "ok")])
    monkeypatch.setattr(github, "push", lambda ws, branch, src="HEAD": next(pushes))
    code, out, created = github.push_or_create(tmp_path, "https://github.com/acme/loopsmith-calc.git", "main")
    assert (code, created) == (0, True)
    assert gh["created"] == [("acme", "loopsmith-calc", True)]  # same owner and name as the remote
    assert "Created acme/loopsmith-calc" in out


def test_push_or_create_leaves_other_failures_alone(gh, monkeypatch, tmp_path):
    gh["repos"].add("me/loopsmith-calc")
    monkeypatch.setattr(github, "push", lambda ws, branch, src="HEAD": (1, "remote: Repository not found."))
    assert github.push_or_create(tmp_path, "https://github.com/me/loopsmith-calc.git", "main") == \
        (1, "remote: Repository not found.", False)
    monkeypatch.setattr(github, "push", lambda ws, branch, src="HEAD": (1, "rejected: non-fast-forward"))
    assert github.push_or_create(tmp_path, "https://github.com/me/x.git", "main")[2] is False
    assert gh["created"] == []


def test_set_remote_adds_then_replaces_origin(tmp_path):
    github.git(tmp_path, "init", "-q")
    github.set_remote(tmp_path, "https://github.com/me/a.git")
    github.set_remote(tmp_path, "https://github.com/me/b.git")
    assert github.git(tmp_path, "remote", "get-url", "origin")[1].strip() == "https://github.com/me/b.git"
