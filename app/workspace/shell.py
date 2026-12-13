"""Shell commands in a project workspace, and the workspace conventions every part of Loopsmith shares."""
import os
import shutil
import signal
import subprocess
from pathlib import Path

IGNORE_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".pytest_cache",
               ".mypy_cache", "target", ".next", ".idea", ".vscode"}
PROTECTED = ".loopsmith"  # acceptance tests + checks live here; the builder may not touch them
DRAIN_SECONDS = 5  # how long to wait for the rest of the output of a command that was killed


def run_shell(cmd: str, cwd: Path, timeout: int) -> tuple[int, str]:
    """Runs in the project's sandbox container when sandboxes are on, otherwise locally."""
    from . import leases, sandbox
    key = sandbox.key_for(cwd)
    if not key:
        return _local(cmd, cwd, timeout)
    pid, box = key
    prof = sandbox.effective_profile(pid, box)
    name = sandbox.name(pid, box, prof)
    try:  # the agent's (or this command's) lease on the workspace's sandbox: requested here, on its first command
        with leases.use(name, pid, box, prof, cmd, capped=sandbox.enabled()):
            if sandbox.enabled():
                try:
                    code, out = sandbox.run(pid, cmd, timeout, box)
                except Exception as e:
                    code, out = 125, f"sandbox error: {e}"
            else:
                code, out = _local(cmd, cwd, timeout)
            leases.record_exit(name, code, out)
            return code, out
    except leases.Stopped as e:
        return 125, str(e)


def _local(cmd: str, cwd: Path, timeout: int) -> tuple[int, str]:
    """The command on this machine (sandboxes off, or cwd is no project workspace)."""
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
        try:
            out, _ = proc.communicate(timeout=DRAIN_SECONDS)
        except subprocess.TimeoutExpired as e:  # a process it left in a group of its own still holds the output open
            out = e.output.decode(errors="replace") if isinstance(e.output, bytes) else e.output
        return 124, (out or "") + f"\n[timed out after {timeout}s and was killed]"
