"""
FEAT-17: how the supervisor starts a worker group over several GPUs (scripts/training/lora_ddp.py has the worker's
side): torchrun with one process per GPU, and rank 0's exit code read back from <run>/worker_exit.json, since
torchrun reports any non-zero exit of a rank as its own failure and every rank exits 0.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

EXIT_FILE = "worker_exit.json"


def command(python: str, script: Path | str, job_file: Path | str, world: int,
            checkpoint: Path | str | None = None) -> list[str]:
    """The worker's command: the script itself for one GPU, torchrun with one process per GPU for more."""
    tail = [str(script), "--worker", str(job_file)] + (["--from-checkpoint", str(checkpoint)] if checkpoint else [])
    if world <= 1:
        return [python, *tail]
    return [python, "-m", "torch.distributed.run", "--standalone", f"--nproc_per_node={world}", *tail]


def world_of(job_file: Path | str) -> int:
    try:
        return int((json.loads(Path(job_file).read_text(encoding="utf-8")).get("plan") or {}).get("world_size") or 1)
    except (OSError, ValueError, TypeError):
        return 1


class Launched:
    """The worker group as the supervisor sees one worker: its pid and signals, and rank 0's exit code (torchrun
    itself answers 0 when every rank exited 0)."""

    def __init__(self, process: Any, run_dir: Path):
        self._process, self._file = process, Path(run_dir) / EXIT_FILE
        self.pid = process.pid

    def _code(self, code: int | None) -> int | None:
        if code != 0:
            return code
        try:
            return int(json.loads(self._file.read_text(encoding="utf-8"))["code"])
        except (OSError, ValueError, KeyError, TypeError):
            return code

    def poll(self) -> int | None:
        return self._code(self._process.poll())

    def wait(self, timeout: float | None = None) -> int | None:
        return self._code(self._process.wait(timeout=timeout))

    @property
    def returncode(self) -> int | None:
        return self._code(self._process.returncode)

    def send_signal(self, sig: int) -> None:
        self._process.send_signal(sig)

    def terminate(self) -> None:
        self._process.terminate()

    def kill(self) -> None:
        self._process.kill()
