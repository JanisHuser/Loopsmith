"""Shell commands in a project workspace, and the workspace conventions every part of Loopsmith shares."""
import os
import shutil
import signal
import subprocess
from pathlib import Path

IGNORE_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".pytest_cache",
               ".mypy_cache", "target", ".next", ".idea", ".vscode"}
PROTECTED = ".loopsmith"  # acceptance tests + checks live here; the builder may not touch them


def run_shell(cmd: str, cwd: Path, timeout: int) -> tuple[int, str]:
    """Runs in the project's sandbox container when sandboxes are on, otherwise locally."""
    from . import sandbox
    key = sandbox.key_for(cwd)
    if key and sandbox.enabled():
        try:
            return sandbox.run(key[0], cmd, timeout, key[1])
        except Exception as e:
            return 125, f"sandbox error: {e}"
    proc = subprocess.Popen(cmd, shell=True, executable=shutil.which("bash"), cwd=cwd, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, errors="replace",
                            env={**os.environ, "CI": "1", "TERM": "dumb"}, start_new_session=os.name == "posix")
    try:
        out, _ = proc.communicate(timeout=timeout)
        return proc.returncode, out
    except subprocess.TimeoutExpired:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
        out, _ = proc.communicate()
        return 124, (out or "") + f"\n[timed out after {timeout}s and was killed]"
