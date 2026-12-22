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


def test_ensure_repo_takes_an_existing_repo_only_on_purpose(gh):
    gh["repos"].add("me/loopsmith-calc")
    with pytest.raises(RuntimeError, match="exists already"):
        github.ensure_repo("calc")
    assert github.ensure_repo("calc", reuse=True) == ("https://github.com/me/loopsmith-calc.git", False)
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


@pytest.fixture
def forks(monkeypatch):
    """A fake GitHub for forking: `ready` says whether the fork exists yet, `posts` records the fork requests."""
    state = {"ready": True, "posts": [], "login": "me", "fork_owner": "me"}
    monkeypatch.setattr(config, "GITHUB_TOKEN", "t", raising=False)
    monkeypatch.setattr(config, "GITHUB_OWNER", "", raising=False)
    monkeypatch.setattr(github.time, "sleep", lambda s: None)

    def get(url, **kw):
        if url.endswith("/user"):
            return _Resp(200, {"login": state["login"]})
        if url.endswith(f"/repos/{state['fork_owner']}/calc") and state["ready"]:
            return _Resp(200, {"clone_url": f"https://github.com/{state['fork_owner']}/calc.git"})
        return _Resp(404, {})

    def post(url, **kw):
        state["posts"].append((url, kw["json"]))
        return _Resp(202, {"name": "calc", "owner": {"login": state["fork_owner"]},
                           "parent": {"clone_url": "https://github.com/octo/calc.git"}})

    monkeypatch.setattr(github.httpx, "get", get)
    monkeypatch.setattr(github.httpx, "post", post)
    return state


def test_fork_repo_forks_into_the_tokens_user(forks):
    assert github.fork_repo("https://github.com/octo/calc.git") == \
        ("https://github.com/me/calc.git", "https://github.com/octo/calc.git")
    assert forks["posts"] == [("https://api.github.com/repos/octo/calc/forks", {})]


def test_fork_repo_forks_into_the_configured_organisation(forks, monkeypatch):
    monkeypatch.setattr(config, "GITHUB_OWNER", "acme", raising=False)
    forks["fork_owner"] = "acme"
    assert github.fork_repo("https://github.com/octo/calc")[0] == "https://github.com/acme/calc.git"
    assert forks["posts"][0][1] == {"organization": "acme"}


def test_fork_repo_waits_until_github_has_created_the_fork(forks, monkeypatch):
    forks["ready"] = False
    calls = {"n": 0}
    real = github._find_repo

    def find(owner, name):
        calls["n"] += 1
        forks["ready"] = calls["n"] >= 3  # ready on the third look
        return real(owner, name)

    monkeypatch.setattr(github, "_find_repo", find)
    assert github.fork_repo("https://github.com/octo/calc")[0] == "https://github.com/me/calc.git"
    assert calls["n"] == 3


def test_fork_repo_gives_up_when_the_fork_never_appears(forks):
    forks["ready"] = False
    with pytest.raises(RuntimeError, match="not ready"):
        github.fork_repo("https://github.com/octo/calc", wait=0)


def test_fork_repo_refuses_own_repos_and_needs_a_token(forks, monkeypatch):
    with pytest.raises(RuntimeError, match="Existing repo"):
        github.fork_repo("https://github.com/me/calc")
    assert forks["posts"] == []
    monkeypatch.setattr(config, "GITHUB_TOKEN", "", raising=False)
    with pytest.raises(RuntimeError, match="token"):
        github.fork_repo("https://github.com/octo/calc")


def test_fork_repo_reports_a_failed_request(forks, monkeypatch):
    monkeypatch.setattr(github.httpx, "post", lambda url, **kw: _Resp(403, {}))
    with pytest.raises(RuntimeError, match="fork failed: 403"):
        github.fork_repo("https://github.com/octo/calc")


def test_set_upstream_adds_a_fetch_only_remote(tmp_path):
    github.git(tmp_path, "init", "-q")
    github.set_upstream(tmp_path, "https://github.com/octo/a.git")
    github.set_upstream(tmp_path, "https://github.com/octo/calc.git")
    assert github.git(tmp_path, "remote", "get-url", "upstream")[1].strip() == "https://github.com/octo/calc.git"
    assert github.git(tmp_path, "remote", "get-url", "--push", "upstream")[1].strip() == "no-push"


def test_a_second_request_for_review_updates_the_open_one(monkeypatch):
    sent = {}
    monkeypatch.setattr(github.httpx, "post", lambda url, **kw: Reply(422, {}, "A pull request already exists"))
    monkeypatch.setattr(github.httpx, "get", lambda url, **kw: Reply(200, [{"url": "https://api/pulls/7"}]))
    monkeypatch.setattr(github.httpx, "patch", lambda url, **kw: sent.update({url: kw["json"]}) or Reply(
        200, {"html_url": "https://github.com/o/r/pull/7"}))
    got = github.open_pr("https://github.com/o/r", "work", "main", "Loopsmith: r", "## Add\n- Add two numbers\n")
    assert got.endswith("/pull/7")
    assert sent == {"https://api/pulls/7": {"title": "Loopsmith: r", "body": "## Add\n- Add two numbers\n"}}


class Reply:
    def __init__(self, status, data, text=""):
        self.status_code, self._data, self.text = status, data, text

    def json(self):
        return self._data
