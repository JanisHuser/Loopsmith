import base64

import pytest

from app.workspace import phases, screenshots
from app.core import store

PNG = b"\x89PNG\r\n\x1a\n" + b"fake image data"


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    return store.create_project("web", "a web app")["id"]


def shot_output(data: bytes) -> str:
    return f"noise\n{screenshots.BEGIN}\n{base64.b64encode(data).decode()}\n{screenshots.END}\n"


def test_guess_url_from_the_run_commands():
    assert screenshots.guess_url({"ready": "curl -sf http://0.0.0.0:8000/health"}) == "http://localhost:8000/"
    assert screenshots.guess_url({"start": "uvicorn app:app --port 9000"}) == "http://localhost:9000/"
    assert screenshots.guess_url({"smoke": "python3 calc.py add 1 1"}) == ""


def test_extract_reads_the_png_or_says_why_not():
    assert screenshots.extract(shot_output(PNG)) == (PNG, "")
    assert screenshots.extract(f"{screenshots.NONE} no headless browser\n") == (None, "no headless browser")
    assert screenshots.extract(shot_output(b"<html>"))[0] is None
    assert screenshots.extract(f"{screenshots.BEGIN}\n!!!\n{screenshots.END}")[0] is None


def test_shell_snippet_reports_a_missing_browser(tmp_path):
    from app.workspace.shell import run_shell
    _, out = run_shell(f"PATH=/nonexistent; {screenshots.shell('http://localhost:1/')}".replace(
        "/Applications/", "/nonexistent/"), tmp_path, 30)
    assert screenshots.extract(out)[0] is None and screenshots.NONE in out


def test_save_prunes_and_path_rejects_bad_names(project, monkeypatch):
    monkeypatch.setattr(screenshots, "KEEP", 2)
    names = [screenshots.save(project, PNG) for _ in range(3)]
    assert screenshots.path(project, names[-1]).read_bytes() == PNG
    assert len(list(screenshots.folder(project).glob("*.png"))) == 2
    for bad in ("../project.json", "shot-x.jpg", "nope.png"):
        with pytest.raises(FileNotFoundError):
            screenshots.path(project, bad)


def test_run_app_saves_a_screenshot_of_a_web_app(project, monkeypatch, tmp_path):
    seen = {}

    def fake_run_app(ws, run, rt, st, after_ready="", setup=""):
        seen.update(after=after_ready, setup=setup)
        return {"skipped": False, "passed": True, "stage": "ok", "after_ready": shot_output(PNG)}

    monkeypatch.setattr(phases, "run_app", fake_run_app)
    res, name = screenshots.run_app(project, tmp_path, {"start": "serve --port 8123"}, 10, 10, setup="pip install x")
    assert "http://localhost:8123/" in seen["after"] and "after_ready" not in res
    assert seen["setup"] == "pip install x"
    assert screenshots.path(project, name).read_bytes() == PNG


def test_run_app_without_a_web_app_or_a_browser_has_no_screenshot(project, monkeypatch, tmp_path):
    calls = []

    def fake_run_app(ws, run, rt, st, after_ready="", setup=""):
        calls.append(after_ready)
        return {"skipped": False, "passed": True, "stage": "ok",
                **({"after_ready": f"{screenshots.NONE} no headless browser"} if after_ready else {})}

    monkeypatch.setattr(phases, "run_app", fake_run_app)
    res, name = screenshots.run_app(project, tmp_path, {"smoke": "python3 calc.py"}, 10, 10)
    assert (name, calls) == ("", [""]) and "screenshot_note" not in res  # a CLI: nothing to screenshot
    res, name = screenshots.run_app(project, tmp_path, {"start": "serve --port 8123"}, 10, 10)
    assert name == "" and res["passed"] and res["screenshot_note"] == "no headless browser"


def test_a_broken_screenshot_never_fails_the_run(project, monkeypatch, tmp_path):
    monkeypatch.setattr(phases, "run_app", lambda *a, **k: {"skipped": False, "passed": True, "after_ready": "x"})
    monkeypatch.setattr(screenshots, "extract", lambda out: 1 / 0)
    res, name = screenshots.run_app(project, tmp_path, {"start": "serve --port 8123"}, 10, 10)
    assert name == "" and res["passed"] and "screenshot failed" in res["screenshot_note"]
