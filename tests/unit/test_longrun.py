import pytest

from app.workspace import longrun
from app.agents.tools import ToolBox


@pytest.mark.parametrize("cmd", [
    "python3 -m http.server 8000", "cd web && npm run dev", "npm start", "npx serve .", "npx http-server -p 8080",
    "uvicorn app.main:app --port 8000", "flask run", "python manage.py runserver", "vite", "yarn dev",
    "python3 -m http.server 8000 & sleep 2; curl localhost:8000",
])
def test_servers_are_detected(cmd):
    assert longrun.looks_like_server(cmd)


@pytest.mark.parametrize("cmd", [
    "node --test .loopsmith/acceptance/req_5.test.mjs", "npm test", "npm run build", "pytest -q", "ls -la",
    "vitest run", "timeout 30 bash -c 'python3 -m http.server 8000 & sleep 3; curl -s localhost:8000/'",
    "npm install", "python3 serve_utils.py",
])
def test_ordinary_and_bounded_commands_are_left_alone(cmd):
    assert not longrun.looks_like_server(cmd)


def test_probe_note_suggests_a_bounded_command_with_the_port():
    note = longrun.probe_note("npx http-server -p 8080", 20)
    assert "stopped after 20s" in note and "localhost:8080" in note and "timeout 30" in note


def test_run_command_stops_a_foreground_server_quickly(tmp_path, monkeypatch):
    monkeypatch.setattr(longrun, "PROBE_SECONDS", 1)
    out = ToolBox(tmp_path, "builder", ["run_command"]).t_run_command("python3 -m http.server 0 --bind 127.0.0.1")
    assert out.startswith("exit code: 124") and "stopped after 1s" in out
