"""
The small helper model of RSN-10 (engine/agents/reasoning/assistant.py, switch reasoning.assistant_model, OFF) on this
computer: its CPU-only llama-server for the experiment, and a CPU smoke of the real client against it.

The two models the owner allowed (RSN-SMALL-MODEL, downloaded 2026-12-19), by name or by path:
  qwen3.5-0.8b    ~/00_MODELLI_LLM/Qwen3.5-0.8B-GGUF/Qwen3.5-0.8B-Q4_K_M.gguf          (the helper of the experiment)
  smollm2-135m    ~/00_MODELLI_LLM/SmolLM2-135M-Instruct-GGUF/SmolLM2-135M-Instruct-Q4_K_M.gguf   (the lower bound)

    python scripts/eval/small_helper.py --plan [--helper NAME]     the server command and the models; nothing starts
    python scripts/eval/small_helper.py --smoke [--helper NAME]    CPU only, under 2 minutes: the server started with
                                                                   -ngl 0 and no visible GPU, SMOKE_STRUCTURES asked
                                                                   through assistant.ask(), the server stopped

The server never touches the GPU: -ngl 0 (assistant.server_command) AND CUDA_VISIBLE_DEVICES="" in its environment
(a CUDA build of llama.cpp would otherwise still open a context on the card); the smoke checks nvidia-smi does not
list it. Its threads are capped at half the cores (assistant.threads_for). Loopback only, its own port (HELPER_PORT).

The experiment itself (the helper's hint against silence on hard coding turns, GPU) is
scripts/eval/reasoning_exposure.py --live --assistant NAME, or through the trials runner:
scripts/trials/run_all.py --only gpu-small-helper (pausable with scripts/trials/pause.py, results kept per case).

LAB-2c: the smoke's structures are written here for the smoke (abstract forms, no task, no file, no chat): no
development, held-out or unseen case reaches the helper, and nothing the smoke writes feeds RSN-DATA.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.request
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Iterator

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT, ROOT / "scripts" / "bench"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

MODELS_DIR = Path.home() / "00_MODELLI_LLM"
HELPERS = {
    "qwen3.5-0.8b": MODELS_DIR / "Qwen3.5-0.8B-GGUF" / "Qwen3.5-0.8B-Q4_K_M.gguf",
    "smollm2-135m": MODELS_DIR / "SmolLM2-135M-Instruct-GGUF" / "SmolLM2-135M-Instruct-Q4_K_M.gguf",
}
EXPERIMENT_HELPER, SMOKE_HELPER = "qwen3.5-0.8b", "smollm2-135m"
HELPER_PORT = 8803                         # loopback; never 8770-8779 (8798 TabbyAPI, 8799 the OpenHands API)
HELPER_THREADS = 2                         # reasoning.assistant_threads' default
HELPER_CONTEXT = 2048
HEALTH_WAIT_S = 90
SMOKE_TIMEOUT_S = 10.0                     # per question in the smoke (a cold CPU start); the experiment keeps 3 s

# Written for the smoke only (never a bench problem): four structures a known method fits, one it does not
SMOKE_STRUCTURES = {
    "route": {"entities": ["stops", "roads"], "objective": {"sense": "min", "of": "travel time from stop S to T"},
              "relations": [{"kind": "connects", "between": ["stops", "roads"]}],
              "variables": [{"name": "path", "domain": "order"}], "properties": ["nonnegative_costs"],
              "quantities": {"stops": 30}, "essential": ["roads have minutes as weights"]},
    "ordering": {"entities": ["jobs"], "objective": {"sense": "find", "of": "an order that runs every job"},
                 "relations": [{"kind": "depends_on", "between": ["jobs", "jobs"]}],
                 "variables": [{"name": "position", "domain": "order"}],
                 "constraints": [{"kind": "order", "text": "a job runs after the jobs it depends on"}],
                 "quantities": {"jobs": 12}, "essential": ["the dependencies have no cycle"]},
    "batches": {"entities": ["parcels", "vans"], "objective": {"sense": "min", "of": "number of vans used"},
                "relations": [{"kind": "together", "between": ["parcels", "vans"]}],
                "variables": [{"name": "van", "domain": "category"}],
                "constraints": [{"kind": "capacity", "text": "a van carries at most 100 kg"}],
                "properties": ["batchable"], "quantities": {"parcels": 18}},
    "states": {"entities": ["machine states", "events"], "objective": {"sense": "decide", "of": "whether OFF is "
                                                                       "reachable from ERROR"},
               "relations": [{"kind": "transitions", "between": ["machine states", "events"]}],
               "variables": [{"name": "state", "domain": "category"}], "properties": ["finite_states"],
               "quantities": {"states": 7}},
    "vague": {"entities": ["meeting"], "objective": {"sense": "explain", "of": "why the meeting felt long"}},
}


# --------------------------------------------------------------------------- #
# The CPU-only server
# --------------------------------------------------------------------------- #

def helper_path(name: str) -> Path:
    """A helper by name (HELPERS) or by path; the file must exist (nothing is ever downloaded)."""
    path = HELPERS.get(name) or Path(name).expanduser()
    if not path.is_file():
        raise SystemExit(f"helper model not found: {path} (nothing is downloaded here)")
    return path


def llama_server() -> str:
    from speculation_kind_live import find_binary

    found = find_binary()
    if not found:
        raise SystemExit("no llama-server here (PATH or ~/.local/opt/llama.cpp-b*)")
    return found


def command(model: Path, port: int = HELPER_PORT, threads: int = HELPER_THREADS) -> list[str]:
    from engine.agents.reasoning import assistant

    return [*assistant.server_command(llama_server(), str(model), port, threads, HELPER_CONTEXT), "--no-webui"]


def cpu_only_env() -> dict:
    """The server's environment: no GPU visible (a CUDA build otherwise opens a context even with -ngl 0)."""
    return {**os.environ, "CUDA_VISIBLE_DEVICES": ""}


def healthy(port: int, timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=timeout) as answer:
            return answer.status == 200
    except OSError:
        return False


def gpu_pids() -> set[int]:
    """The processes nvidia-smi shows on the card (empty when it cannot be asked)."""
    try:
        out = subprocess.run(["nvidia-smi", "--query-compute-apps=pid", "--format=csv,noheader"], capture_output=True,
                             text=True, timeout=20).stdout
        return {int(line) for line in out.split() if line.strip().isdigit()}
    except (OSError, subprocess.SubprocessError):
        return set()


def rss_mb(pid: int) -> float | None:
    try:
        for line in Path(f"/proc/{pid}/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024, 1)
    except (OSError, ValueError, IndexError):
        return None
    return None


@contextmanager
def helper_server(model: Path, port: int = HELPER_PORT, threads: int = HELPER_THREADS,
                  log_path: Path | None = None) -> Iterator[subprocess.Popen]:
    """The CPU-only llama-server for the time of the block; stopped (SIGTERM, then SIGKILL) whatever happens. It stays
    in the caller's process group, so a trial stopped at its cap stops it too."""
    if healthy(port):
        raise SystemExit(f"port {port} already answers: another server is there")
    log = (log_path or Path(os.devnull)).open("a", encoding="utf-8")
    process = subprocess.Popen(command(model, port, threads), stdout=log, stderr=subprocess.STDOUT,
                               env=cpu_only_env())
    try:
        deadline = time.monotonic() + HEALTH_WAIT_S
        while not healthy(port):
            if process.poll() is not None:
                raise RuntimeError(f"llama-server exited {process.returncode} (log {log_path})")
            if time.monotonic() > deadline:
                raise RuntimeError(f"llama-server did not answer within {HEALTH_WAIT_S} s (log {log_path})")
            time.sleep(0.5)
        yield process
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)
        log.close()


# --------------------------------------------------------------------------- #
# The smoke (CPU, the real client)
# --------------------------------------------------------------------------- #

def client_settings(port: int, timeout_s: float) -> SimpleNamespace:
    return SimpleNamespace(reasoning=SimpleNamespace(assistant_url=f"http://127.0.0.1:{port}",
                                                     assistant_timeout_s=timeout_s, assistant_name=""))


def smoke(name: str, out: Path, port: int = HELPER_PORT, threads: int = HELPER_THREADS) -> dict:
    """The helper asked SMOKE_STRUCTURES through assistant.ask(): outcome, hint, ms; the server's RSS; no GPU."""
    from engine.agents.reasoning import assistant
    from engine.agents.reasoning import representation as rep

    model = helper_path(name)
    out.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    rows, on_gpu, rss = [], None, None
    with helper_server(model, port, threads, out / "helper-server.log") as process:
        load_s = round(time.monotonic() - started, 1)
        on_gpu = process.pid in gpu_pids()
        settings = client_settings(port, SMOKE_TIMEOUT_S)
        for key, raw in SMOKE_STRUCTURES.items():
            structure, errors = rep.parse_object(raw)
            if structure is None:
                rows.append({"structure": key, "outcome": "invalid", "reason": "; ".join(errors)})
                continue
            found = asyncio.run(assistant.ask(settings, structure))
            rows.append({"structure": key, "outcome": found.outcome, "hint": found.hint, "reason": found.reason,
                         "ms": round(found.ms)})
        rss = rss_mb(process.pid)
    report = {"helper": name, "model": str(model), "model_mb": round(model.stat().st_size / 2**20),
              "threads": assistant.threads_for(threads), "port": port, "load_s": load_s, "rss_mb": rss,
              "on_gpu": on_gpu, "seconds": round(time.monotonic() - started, 1), "rows": rows,
              "passed": not on_gpu and all(r["outcome"] in (assistant.HINT, assistant.ABSTAIN, assistant.FALLBACK)
                                           for r in rows)}
    (out / "smoke.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    return report


def smoke_text(report: dict) -> str:
    lines = [f"helper {report['helper']} ({report['model_mb']} MB), {report['threads']} threads, loaded in "
             f"{report['load_s']} s, RSS {report['rss_mb']} MB, on the GPU: {report['on_gpu']}"]
    for row in report["rows"]:
        lines.append(f"  {row['structure']:<9} {row['outcome']:<9} {row.get('ms', '-'):>6} ms  "
                     f"{row.get('hint') or row.get('reason') or ''}"[:160])
    lines.append(f"{'passed' if report['passed'] else 'FAILED'} in {report['seconds']} s")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="RSN-10's small helper on the CPU: its server and a smoke")
    parser.add_argument("--plan", action="store_true", help="the command and the models; nothing starts")
    parser.add_argument("--smoke", action="store_true", help="CPU only: start, ask, stop (under 2 minutes)")
    parser.add_argument("--helper", default="", help=f"one of {', '.join(HELPERS)} or a GGUF path")
    parser.add_argument("--port", type=int, default=HELPER_PORT)
    parser.add_argument("--threads", type=int, default=HELPER_THREADS)
    parser.add_argument("--out", type=Path,
                        default=ROOT / "data" / "trials" / f"{date.today().isoformat()}-small-helper")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.port in range(8770, 8780):
        parser.error("ports 8770-8779 are never used")
    if args.smoke:
        report = smoke(args.helper or SMOKE_HELPER, args.out, args.port, args.threads)
        print(json.dumps(report, indent=1) if args.json else smoke_text(report))
        return 0 if report["passed"] else 1
    for name, path in HELPERS.items():
        size = f"{path.stat().st_size / 2**20:.0f} MB" if path.is_file() else "MISSING"
        print(f"{name:<14} {size:>8}  {path}")
    model = helper_path(args.helper or EXPERIMENT_HELPER)
    print("server (CPU only, CUDA_VISIBLE_DEVICES=''):", " ".join(command(model, args.port, args.threads)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
