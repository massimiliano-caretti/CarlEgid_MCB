"""
UNS-7 / I213 E1: llama-imatrix under the fine-tuning's GPU rules (lora_imatrix.py plans the command). It

  waits     while the engine's lease (lease.json, written by training/lease_keeper.py for the export) says pause:
            the owner is not away yet, or a chat turn needs the VRAM; no lease file = go (the command line)
  yields    when the lease says pause during the pass: the binary is stopped, the VRAM freed, and the pass starts
            again from its first chunk once the lease says go (a restart, never a half matrix)
  records   <state> (gpu.json: status, holds_gpu, pid, restarts) for the lease keeper and the one-GPU-job check
  renames   the partial output to the final name only after a successful pass (the cache never holds half a file)

    python lora_imatrix_run.py --state S [--lease L] --partial P --output O -- llama-imatrix ... -o P

Low CPU priority (nice 10 on POSIX). Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

POLL_S = 2.0
STOP_WAIT_S = 30.0


def read_lease(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_state(path: Path, **state) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps({**state, "pid": os.getpid(), "updated": time.time()}, sort_keys=True),
                         encoding="utf-8")
    os.replace(temporary, path)


def _go(lease: Path | None) -> bool:
    return lease is None or read_lease(lease).get("state", "run") == "run"


def _lower_priority() -> None:                         # pragma: no cover - runs in the child
    try:
        os.nice(10)
    except OSError:
        pass


def _start(argv: list[str]) -> subprocess.Popen:
    extra = {"preexec_fn": _lower_priority} if os.name == "posix" else {}
    return subprocess.Popen(argv, **extra)


def _stop(process) -> None:
    process.terminate()
    try:
        process.wait(timeout=STOP_WAIT_S)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def supervise(argv: list[str], state: Path, lease: Path | None, partial: Path, output: Path,
              start: Callable[[list[str]], object] = _start, sleep: Callable[[float], None] = time.sleep,
              poll_s: float = POLL_S) -> int:
    """Runs the pass to its end under the lease; the exit code of the binary (0: the output is in place)."""
    restarts = 0
    while True:
        while not _go(lease):
            write_state(state, status="running", holds_gpu=False, restarts=restarts,
                        reason=read_lease(lease).get("reason") or "waiting for the GPU")      # lease: not None
            sleep(poll_s)
        write_state(state, status="running", holds_gpu=True, restarts=restarts, reason="")
        process = start(argv)
        while process.poll() is None:
            if not _go(lease):
                _stop(process)
                restarts += 1
                print(f"imatrix: the GPU is needed ({read_lease(lease).get('reason') or 'pause'}): stopped, it "
                      "starts again when the lease allows", flush=True)
                break
            sleep(poll_s)
        else:
            code = process.returncode
            if code == 0 and Path(partial).is_file():
                os.replace(partial, output)
                write_state(state, status="finished", holds_gpu=False, restarts=restarts, reason="")
                return 0
            write_state(state, status="failed", holds_gpu=False, restarts=restarts,
                        reason=f"llama-imatrix exited with {code}" if code else "no imatrix file was written")
            return code or 1


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--" not in argv:
        print("usage: lora_imatrix_run.py --state S [--lease L] --partial P --output O -- llama-imatrix ...",
              file=sys.stderr)
        return 2
    split = argv.index("--")
    parser = argparse.ArgumentParser(description="llama-imatrix under the fine-tuning's GPU lease")
    for name in ("--state", "--partial", "--output"):
        parser.add_argument(name, required=True)
    parser.add_argument("--lease", default="", help="the engine's lease.json (absent: nothing to wait for)")
    args = parser.parse_args(argv[:split])
    command = argv[split + 1:]
    if not command:
        print("no llama-imatrix command after --", file=sys.stderr)
        return 2
    return supervise(command, Path(args.state), Path(args.lease) if args.lease else None, Path(args.partial),
                     Path(args.output))


if __name__ == "__main__":
    sys.exit(main())
