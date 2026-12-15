"""The system honeytoken: a 256-character secret, regenerated every 30 minutes, planted in the app's environment."""
from app.core import config
from app.workspace import honeypot


def test_the_token_is_256_chars_stable_in_the_window_and_rotates_after_30_minutes(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    a = honeypot.current(now=1000)
    assert len(a) == honeypot.LENGTH == 256 and a.isalnum()
    assert honeypot.current(now=1000 + honeypot.PERIOD - 1) == a  # same within the window
    b = honeypot.current(now=1000 + honeypot.PERIOD)  # regenerated after 30 minutes
    assert b != a and len(b) == 256


def test_found_needs_the_exact_token(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    tok = honeypot.current()
    assert honeypot.found(tok, f"the app leaked {tok} in its response")
    assert not honeypot.found(tok, "no token here")
    assert not honeypot.found("", "anything")


def test_plant_puts_the_token_in_the_app_environment_only():
    out = honeypot.plant("SECRET", "python3 server.py")
    assert out == "export HONEYTOKEN=SECRET; python3 server.py"
    assert honeypot.plant("SECRET", "") == ""  # a command-line tool has no lasting process


def test_a_corrupt_store_is_replaced(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    (tmp_path / "honeypot.json").write_text("not json")
    assert len(honeypot.current()) == 256
