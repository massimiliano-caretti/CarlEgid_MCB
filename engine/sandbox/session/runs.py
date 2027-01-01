"""
One command of run_sandboxed (engine/sandbox/core/runner.py) in the chat's session container.

run_in_session(plan, command, ...) prepares the plan (binding.prepare: the container runs, the prefix is its exec) and
runs the command there with its own mark (CARLEGID_EXEC=<id>): a timeout or a Stop kills, inside the container, every
process carrying that mark, so nothing of the command outlives it while the container stays for the next one. The
container is busy while the command runs (the idle stop never takes it). A container that vanished under the engine
(removed by hand, the runtime restarted) is noticed from the runtime's own error, forgotten, and the command runs once
more in a new one: it never ran the first time. None = the command does not run in the container (the plan is back
on its own sandbox, with the reason): run_sandboxed runs it as before.
"""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any, Callable

from engine.sandbox.session.binding import container_gone, prepare, restore, run_argv, stop_run
from engine.sandbox.session.manager import MANAGER


async def run_in_session(plan: Any, command: list[str] | str, cwd: Path, timeout_s: float,
                         extra_env: dict[str, str] | None = None,
                         on_output: Callable[[bytes], None] | None = None) -> tuple[int, str, str] | None:
    """(exit code, output, mark) of the command run in the session container; None = not run there."""
    from engine.sandbox.core.process import run_process

    for attempt in (1, 2):
        runnable = await prepare(plan, command, cwd)
        binding = plan.session
        if not binding.active:
            return None
        container, mark = binding.container, uuid.uuid4().hex[:16]
        wrapped = plan.wrap_shell(runnable) if isinstance(runnable, str) else plan.wrap(list(runnable))
        wrapped = run_argv(plan, wrapped, mark, extra_env)
        live = {"on_output": on_output} if on_output is not None else {}
        MANAGER.acquire(container)
        try:
            code, output = await run_process(wrapped, cwd, timeout_s, shell=False, extra_env=extra_env,
                                             base_env=plan.environment(), **live)
        except BaseException:
            await stop_run(plan, mark)              # Stop: the command never outlives its run
            raise
        finally:
            MANAGER.release(container)
        if code == -1 and output.startswith("Timed out"):
            await stop_run(plan, mark)              # killing the runtime's client does not stop the command
        if attempt == 1 and container_gone(code, output):
            await asyncio.to_thread(MANAGER.forget, container)
            restore(plan)
            continue
        return code, output, mark
    return None


__all__ = ["run_in_session"]
