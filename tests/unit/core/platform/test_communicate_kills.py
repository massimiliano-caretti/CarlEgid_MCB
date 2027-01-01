"""
I218 P1-1 engine/core/platform/processes.communicate: a child is never left running when its caller stops (a Stop
cancels the turn) or its time limit passes; a normal run is unchanged.
"""

from __future__ import annotations

import asyncio
import os
import sys

import pytest

from engine.core.platform.os_support import new_session_options
from engine.core.platform.processes import communicate

SLEEPER = [sys.executable, "-c", "import time; time.sleep(60)"]


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


async def _start(command):
    return await asyncio.create_subprocess_exec(*command, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.PIPE, **new_session_options())


def test_a_cancelled_caller_kills_and_reaps_the_child():
    async def scenario():
        process = await _start(SLEEPER)
        task = asyncio.create_task(communicate(process))
        await asyncio.sleep(0.2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return process

    process = asyncio.run(scenario())
    assert process.returncode is not None and not _alive(process.pid)


def test_the_time_limit_kills_the_child_and_raises_timeout():
    async def scenario():
        process = await _start(SLEEPER)
        with pytest.raises(asyncio.TimeoutError):
            await communicate(process, timeout=0.2)
        return process

    process = asyncio.run(scenario())
    assert process.returncode is not None and not _alive(process.pid)


def test_a_normal_run_returns_the_output():
    async def scenario():
        process = await _start([sys.executable, "-c", "print('ok')"])
        return await communicate(process, timeout=30), process.returncode

    (out, _), code = asyncio.run(scenario())
    assert out.strip() == b"ok" and code == 0
