"""
Running a process with a bounded output (moved from engine/tools/code/execution.py, which re-exports these names: the
sandbox runner and every tool start their programs here). The process starts in its own group: on timeout or Stop the
whole tree is terminated; its output is kept as head + tail (a command printing hundreds of MB never fills the RAM).
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Callable

from engine.core.platform import spawn
from engine.core.platform.os_support import is_windows, resolve_shell, shell_argv
from engine.core.platform.processes import terminate_process_group

# Output kept in memory per process: the head and the latest bytes (the middle of a huge output is dropped with a
# marker; command_observation shows head/tail anyway). A command printing hundreds of MB no longer fills the RAM.
OUTPUT_HEAD_BYTES = 1 * 2**20
OUTPUT_TAIL_BYTES = 4 * 2**20
READ_CHUNK = 65536


class CappedOutput:
    """Bytes of a stream: the first `head` bytes and a ring of the last `tail` bytes (amortised O(1) per chunk)."""

    def __init__(self, head: int = OUTPUT_HEAD_BYTES, tail: int = OUTPUT_TAIL_BYTES):
        self.head_limit, self.tail_limit = head, tail
        self.head = bytearray()
        self.tail = bytearray()
        self.total = 0

    def add(self, chunk: bytes) -> None:
        self.total += len(chunk)
        room = self.head_limit - len(self.head)
        if room > 0:
            self.head += chunk[:room]
            chunk = chunk[room:]
        if chunk:
            self.tail += chunk
            if len(self.tail) > 2 * self.tail_limit:            # trim rarely: amortised linear
                del self.tail[:len(self.tail) - self.tail_limit]

    @property
    def dropped(self) -> int:
        return max(0, self.total - len(self.head) - min(len(self.tail), self.tail_limit))

    def data(self) -> bytes:
        tail = bytes(self.tail[-self.tail_limit:]) if self.tail else b""
        if not self.dropped:
            return bytes(self.head) + tail
        return bytes(self.head) + f"\n[... {self.dropped} bytes of output omitted ...]\n".encode() + tail

    def text(self) -> str:
        return self.data().decode(errors="replace")


async def read_capped(stream: asyncio.StreamReader | None, sink: CappedOutput,
                      on_chunk: Callable[[bytes], None] | None = None) -> None:
    if stream is None:
        return
    while True:
        chunk = await stream.read(READ_CHUNK)
        if not chunk:
            return
        sink.add(chunk)
        if on_chunk is not None:
            on_chunk(chunk)                     # a live view of the output (a coding harness's progress)


def process_env(base_env: dict[str, str] | None = None, extra_env: dict[str, str] | None = None) -> dict[str, str]:
    """The environment run_process gives a program (the warm test runner starts its server with the same one)."""
    from engine.storage.temporary_chat import subprocess_env     # a temporary chat's programs: its own tmp/ ({} else)
    return {**(os.environ if base_env is None else base_env), "PYTHONUNBUFFERED": "1", "MPLBACKEND": "Agg",
            **subprocess_env(), **(extra_env or {})}


async def run_process(
    command: list[str] | str,
    cwd: Path,
    timeout_s: float,
    shell: bool = False,
    extra_env: dict[str, str] | None = None,
    stdout_file=None,
    base_env: dict[str, str] | None = None,
    on_output: Callable[[bytes], None] | None = None,
    adopt: Callable[[object, CappedOutput], bool] | None = None,
    idle_s: float = 0.0,
) -> tuple[int, str]:
    """
    Runs a process and returns (exit code, combined output; at most the head and tail of a huge output).
    The process starts in its own group: on timeout or Stop the whole tree is terminated
    (including the subprocesses started by scripts or shell pipelines).
    base_env: the environment to start from (default: the engine's; sandbox plans pass one without secrets).
    on_output: called with each chunk as it is read (synchronous, in the event loop; the capped output is unchanged).
    adopt: called at the time limit with the process and its output so far; True = it took the process over (run in
    the background, engine/tools/code/background_commands.py): nothing is killed and (-1, the output so far) returned.
    idle_s: stopped, as at its time limit, once its whole tree has done nothing for so long (idle.py; 0 = never).
    """
    env = process_env(base_env, extra_env)
    stdout = stdout_file if stdout_file is not None else asyncio.subprocess.PIPE
    stderr = asyncio.subprocess.PIPE if stdout_file is not None else asyncio.subprocess.STDOUT
    common = dict(cwd=cwd, env=env, stdout=stdout, stderr=stderr, start_new_session=True)
    # POSIX: the child starts from a worker thread (core/platform/spawn.py, PERF1): uvloop's fork on the loop held it
    # 156 ms at 1 GB of engine (bench/engine_micro spawn_lag_*), on every command of a coding turn
    if shell and not is_windows():              # Popen(shell=True, executable=...): [shell, "-c", command]
        process = await spawn.start(command, shell=True, executable=resolve_shell().program, **common)
    elif shell:                                 # Windows: Git Bash / WSL bash / PowerShell, by explicit argv
        process = await spawn.start(*shell_argv(command), **common)
    else:
        process = await spawn.start(*command, **common)
    captured = CappedOutput()

    async def finish() -> None:
        await read_capped(process.stdout if stdout_file is None else process.stderr, captured, on_output)
        await process.wait()
    try:
        if idle_s > 0:
            from engine.sandbox.core.idle import finish_or_idle
            await finish_or_idle(finish(), process, captured, timeout_s, idle_s)
        else:
            await asyncio.wait_for(finish(), timeout=timeout_s)
    except asyncio.TimeoutError as limit:
        idle = getattr(limit, "idle_for", 0.0)      # an idle program is never taken over: it would wait for ever
        if not idle and adopt is not None and adopt(process, captured):
            return -1, captured.text()              # still running: its new owner reads the rest of its output
        await terminate_process_group(process)
        # what the process printed before the limit tells why it hung (the first line stays the timeout marker
        # that sandbox.exit_kind recognises)
        partial = captured.text().strip()
        message = f"Timed out after {timeout_s if not idle else limit.ran_for:.0f} seconds: process terminated."
        if idle:
            message += "\n" + limit.note()
        return -1, f"{message}\n--- output before the timeout ---\n{partial}" if partial else message
    except asyncio.CancelledError:
        await asyncio.shield(terminate_process_group(process))
        raise
    return process.returncode, captured.text()


__all__ = ["CappedOutput", "OUTPUT_HEAD_BYTES", "OUTPUT_TAIL_BYTES", "READ_CHUNK", "process_env", "read_capped", "run_process"]
