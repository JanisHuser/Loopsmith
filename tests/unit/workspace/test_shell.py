"""run_shell without sandboxes."""
import os
import signal
import time

import pytest

from app.workspace import shell


@pytest.mark.skipif(os.name != "posix", reason="process groups")
def test_a_server_that_left_its_process_group_does_not_hold_up_the_command(tmp_path):
    """`timeout 10 bash -c 'server &'` puts the server in a group of its own: killing ours does not reach it, and it
    keeps the output open."""
    escape = ("import os,time; print('started', flush=True); pid = os.fork();\n"
              "if pid: open('pid', 'w').write(str(pid)); time.sleep(30)\n"
              "else: os.setpgid(0, 0); time.sleep(30)\n")
    (tmp_path / "escape.py").write_text(escape)
    start = time.monotonic()
    try:
        code, out = shell.run_shell("python3 escape.py", tmp_path, 1)
        assert time.monotonic() - start < 15
        assert code == 124 and "started" in out and "timed out after 1s" in out
    finally:
        os.kill(int((tmp_path / "pid").read_text()), signal.SIGKILL)
