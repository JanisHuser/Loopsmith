import pytest

from app import config, github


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
