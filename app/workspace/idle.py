"""Idle sandboxes are removed (no LLM).

  main workspace (dev)   removed once nobody has used it for SANDBOX_IDLE_MINUTES; the next command (a chat, the
                         loop's steps on main) makes a new one from the project's provisioned image
  prod                   made for one use and removed after it (sandbox.fresh_prod); one left behind (a restart in
                         the middle of a run gate, a failed removal) goes here once idle
  features               a feature's sandbox goes with its clone (clones.close); one left behind goes here once idle
  your demo              not here: it goes with Stop app

Who uses a sandbox comes from the leases (app/workspace/leases.py): a sandbox someone holds or waits for is never
removed, and one that is being removed makes a new holder wait until it is gone. reap() runs every INTERVAL seconds
in a thread started with the server (start()); it starts no LLM work.
"""
import threading
import time

from ..core import config, store
from . import clones, leases, sandbox

INTERVAL = 60
_started = threading.Event()


def _watched(pid: str, sid: str, prof: str) -> bool:
    return sid != sandbox.DEMO and (prof == "prod" or sid == "" or not clones.exists(pid, sid))


def reap(now: float | None = None) -> list[str]:
    """Remove the watched sandboxes idle for SANDBOX_IDLE_MINUTES or longer. Returns the names removed."""
    minutes = float(config.SANDBOX_IDLE_MINUTES or 0)
    if minutes <= 0 or not sandbox.enabled():
        return []
    gone: list[str] = []
    for pid, sid, prof, name in sandbox.existing():
        if not pid or not _watched(pid, sid, prof) or not leases.claim_idle(name, pid, sid, prof, minutes * 60, now):
            continue
        try:
            sandbox.reset(pid, sid, profiles=(prof,))
            gone.append(name)
            store.emit(pid, "info", f"sandbox {name} removed: unused for {minutes:g} min (made again when needed)")
        except Exception as e:  # tried again at the next round
            store.emit(pid, "warn", f"could not remove the idle sandbox {name}: {e}")
        finally:
            leases.removed(name)
    return gone


def _loop() -> None:
    while True:
        time.sleep(INTERVAL)
        try:
            reap()
        except Exception:  # Docker unreachable or a project gone: the next round tries again
            pass


def start() -> None:
    """Start the reaper thread (once)."""
    if _started.is_set():
        return
    _started.set()
    threading.Thread(target=_loop, name="sandbox-idle", daemon=True).start()
