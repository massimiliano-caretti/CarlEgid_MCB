"""
Short probe commands (nvidia-smi, nmcli...) run in a worker thread.

Background jobs call these probes. With asyncio.create_subprocess_exec, a probe that is being spawned
when the event loop shuts down cannot be cancelled (its pipe-connection step ignores cancellation) and
the shutdown hangs. subprocess.run in a thread always ends within its timeout.
"""

from __future__ import annotations

import asyncio
import shutil
import subprocess


async def run_quick(args: list[str], timeout: float = 10.0) -> tuple[int | None, str]:
    """(exit code, stdout as text); (None, "") when the program is missing or the timeout expires."""
    if not args or not shutil.which(args[0]):
        return None, ""
    try:
        result = await asyncio.to_thread(subprocess.run, args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                         stdin=subprocess.DEVNULL, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None, ""
    return result.returncode, result.stdout.decode(errors="replace")
