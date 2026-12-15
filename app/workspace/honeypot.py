"""The system honeypot: a secret canary token planted where the attacked app runs, so a breach can be PROVEN, not just
claimed. The token is put in the running app's environment (the HONEYTOKEN variable), exported only for the app's start
command, so the exploiter's own scripts and tools never see it (app/workspace/phases.py runs start and the exploit in
separate shells). The only way to obtain it is to make the APP reveal it — through command execution (a child process
inherits the app's environment), a debug or error page, or any read of its own environment.

The exploiter proves a real breach by submitting the token it extracted; app/workspace/arena.py checks the live value.

The token is a 256-character random string, regenerated every 30 minutes (<data>/honeypot.json, shared by every arena
of this Loopsmith instance in the window). A token captured in an earlier run, or read from a log, therefore cannot
prove a later breach: only a value a live exploit extracts now matches the arena's planted token.
"""
import json
import secrets
import string
import threading
import time

from ..core import config

LENGTH = 256
PERIOD = 1800  # the token is regenerated every 30 minutes
ENV_VAR = "HONEYTOKEN"
_ALPHABET = string.ascii_letters + string.digits  # no shell metacharacters: safe to place in a command unquoted
_lock = threading.Lock()


def _store():
    return config.DATA_DIR / "honeypot.json"


def _generate() -> str:
    return "".join(secrets.choice(_ALPHABET) for _ in range(LENGTH))


def current(now: float | None = None) -> str:
    """The token valid now. A new one is generated when none is stored or the stored one is at least PERIOD old."""
    now = time.time() if now is None else now
    with _lock:
        path = _store()
        rec: dict = {}
        if path.exists():
            try:
                rec = json.loads(path.read_text())
            except ValueError:
                rec = {}
        if not isinstance(rec.get("secret"), str) or len(rec["secret"]) != LENGTH or now - rec.get("at", 0) >= PERIOD:
            rec = {"secret": _generate(), "at": now}
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(rec))
        return rec["secret"]


def found(secret: str, text: str) -> bool:
    """Whether `text` contains the token — i.e. the exploiter made the app reveal the live canary."""
    return bool(secret) and secret in (text or "")


def plant(secret: str, start: str) -> str:
    """The app's start command with the token exported into its environment only. '' start (a command-line tool) is
    returned unchanged: there is no lasting process to carry the environment."""
    return f"export {ENV_VAR}={secret}; {start}" if start.strip() else start
