"""Review r10: a VPN status command that does not answer in time is stopped, not left running."""

import asyncio
import os
import sys
import time
from pathlib import Path

import pytest

from engine.integrations import remote_access


@pytest.mark.skipif(not Path("/proc").is_dir(), reason="needs /proc")
def test_timed_out_command_is_killed_and_reaped(tmp_path):
    pid_file = tmp_path / "pid"
    script = f"import os, time; open({str(pid_file)!r}, 'w').write(str(os.getpid())); time.sleep(30)"
    code, out = asyncio.run(remote_access.run_command([sys.executable, "-c", script], timeout_s=1.5))
    assert (code, out) == (1, "")
    pid = int(pid_file.read_text())
    time.sleep(0.2)
    try:
        state = Path(f"/proc/{pid}/stat").read_text().split(")")[-1].split()[0]
    except FileNotFoundError:
        state = "gone"
    if state != "gone":
        os.kill(pid, 9)                       # do not leave it behind when the test fails
    assert state == "gone", f"the timed-out process is still there (state {state})"
