"""
A command that only waits is stopped before its time limit (engine/sandbox/core/idle.py). Trial 2026-12-31: Godot, started in
a folder without a project, held a turn for 9 minutes 42 seconds.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from engine.sandbox.core import idle
from engine.sandbox.core.idle import may_judge
from engine.sandbox.core.process import run_process

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell lines")
WAIT = f"{sys.executable} -c 'import select; select.select([], [], [], 60)'"


@pytest.mark.asyncio
async def test_a_command_that_only_waits_is_stopped_and_explained(tmp_path):
    started = time.monotonic()
    code, output = await run_process(f"echo ready; echo $$ > pid; {WAIT}", tmp_path, 40, shell=True, idle_s=1.5)
    assert code == -1 and time.monotonic() - started < 20
    assert output.startswith("Timed out after") and "doing nothing" in output and "ready" in output
    with pytest.raises(ProcessLookupError):
        os.kill(int((tmp_path / "pid").read_text()), 0)


@pytest.mark.asyncio
async def test_an_idle_command_is_never_handed_to_the_background(tmp_path):
    taken = []
    code, output = await run_process(WAIT, tmp_path, 40, shell=True, idle_s=1.5, adopt=lambda *a: taken.append(a) or True)
    assert code == -1 and "doing nothing" in output and not taken


@pytest.mark.asyncio
@pytest.mark.parametrize("line, limit, code", [
    ("for i in 1 2 3 4 5 6 7 8 9 10; do echo $i; sleep 0.4; done", 30, 0),                    # it prints
    ("i=0; while [ $i -lt 9 ]; do i=$((i+1)); sleep 0.4; done", 30, 0),                       # it starts programs
    (f"{sys.executable} -c 'import time; t=time.time()\nwhile time.time()-t < 4: pass'", 30, 0),    # it computes
    ("exit 3", 30, 3)])
async def test_a_command_that_works_is_left_alone(tmp_path, line, limit, code):
    found, output = await run_process(line, tmp_path, limit, shell=True, idle_s=1.5)
    assert found == code and "doing nothing" not in output


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="/proc")
def test_a_program_that_began_and_ended_between_two_looks_is_seen():
    """The looks fell five times in a row between two short programs of a loop, which was taken for idle."""
    shell = subprocess.Popen(["sh", "-c", "read go; true | cat; /bin/true; read end"], stdin=subprocess.PIPE)
    try:
        time.sleep(0.3)
        before = idle._look(shell.pid)
        assert idle._look(shell.pid)[3] == before[3]                        # nothing ended: the same number
        shell.stdin.write(b"\n")
        shell.stdin.flush()
        deadline = time.monotonic() + 20
        while idle._look(shell.pid)[3] == before[3] and time.monotonic() < deadline:
            time.sleep(0.05)
        after = idle._look(shell.pid)
        assert after[0] == before[0] and after[3] > before[3]
    finally:
        shell.kill()
        shell.wait()


@pytest.mark.asyncio
async def test_the_time_limit_still_holds(tmp_path):
    code, output = await run_process(WAIT, tmp_path, 1, shell=True, idle_s=30)
    assert code == -1 and output.startswith("Timed out after 1 seconds") and "doing nothing" not in output


def plan(**fields):
    return SimpleNamespace(**{"network": False, "limited_hosts": (), "container_engine": "", "session": None, **fields})


def test_only_a_silence_that_means_waiting_is_judged():
    assert may_judge("godot --headless", plan()) and may_judge("make -j4", plan())
    assert not may_judge("make", plan(), asked_limit=True) and not may_judge("python train.py", plan(), gpu=True)
    for fields in ({"network": True}, {"limited_hosts": ("pypi.org",)}, {"container_engine": "docker"}, {"session": object()}):
        assert not may_judge("make", plan(**fields))
    for line in ("sleep 200; echo done", "tail -f a.log", "flock a.lock make", "docker build .", "python -c 'time.sleep(99)'"):
        assert not may_judge(line, plan()), line
