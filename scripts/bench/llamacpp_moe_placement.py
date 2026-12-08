"""
CarlEgid's MoE placement on llama-server, measured (engine/llm/backends/llamacpp/moe_placement.py, profile.py): the
command the backend plans for a GGUF (which layers' experts stay in RAM, --no-op-offload when the op offload's copies
would not fit) against the old rule (the first N layers in RAM, --n-cpu-moe N), on the same build, model and machine.
Learned from the colibrì comparison (docs/research/2026-12-07-colibri-compared.md).

    python scripts/bench/llamacpp_moe_placement.py --gguf MODEL.gguf --dry-run      # the commands, nothing started
    flock <gpu.lock> python scripts/bench/llamacpp_moe_placement.py --gguf MODEL.gguf --port 8783

ARMS (--arms, in this order by default):
  planned       build_server_args + op_offload_args with plan_cpu_moe's count, as CarlEgid starts the model
  prefix-noop   the old placement (the loop ignored: the first N layers in RAM) with --no-op-offload
  prefix        the old command exactly (on Inkling-2-Mini it cannot start: a 7.8 GB compute buffer)
One server per arm on --port (8783-8789 only, never CarlEgid's 8770-8779): started, /health waited for, one warm-up
and --runs requests of a ~PROMPT_TOKENS-token prompt and --tokens generated tokens at temperature 0 (/completion,
cache_prompt off), llama-server's own timings kept (prompt_per_second, predicted_per_second), the VRAM the process
holds (nvidia-smi), then stopped (SIGTERM to its process group, SIGKILL after 30 s). No speculation (the placement
alone is measured). The plan counts the free VRAM nvidia-smi reports now (or --free-mb) and the reserve CarlEgid
keeps (auto: max(1 GB, 8%), or --reserve-mb).

GUARDS: the port must be free and in 8783-8789; with any other compute process on the GPU the run refuses
(--allow-busy to go on); --help is read with CUDA_VISIBLE_DEVICES="" (the GPU is not touched by it). Results:
data/bench/llamacpp_moe_placement/<stamp>.json (+ one server log per arm beside it).
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from engine.llm.backends.llamacpp import moe_placement as placement  # noqa: E402
from engine.llm.backends.llamacpp.gguf_header import as_show  # noqa: E402
from engine.llm.backends.llamacpp.profile import (auto_reserve_mb, op_offload_args, plan_cpu_moe,  # noqa: E402
                                                  profile_from_show)
from engine.llm.backends.llamacpp.server_args import build_server_args, parse_help  # noqa: E402

OUT_DIR = ROOT / "data" / "bench" / "llamacpp_moe_placement"
PORTS = range(8783, 8790)
ARMS = ("planned", "prefix-noop", "prefix")
DEFAULT_GGUF = "~/00_MODELLI_LLM/Inkling-2-Mini/Inkling-2-Mini.gguf"
PROMPT_TOKENS = 1500
PARAGRAPH = ("A Mixture-of-Experts layer routes every token to a few of its experts; the others stay idle. When the "
             "experts do not fit in the graphics memory, some stay in the computer's memory and are read by the "
             "processor, which is slower. Which layers stay there decides how fast the model answers. ")


def prompt_text(tokens: int = PROMPT_TOKENS) -> str:
    """About `tokens` tokens (~60 per paragraph), ending with a request that makes the model write."""
    copies = max(1, tokens // 60)
    return "\n".join(f"{i + 1}. {PARAGRAPH}" for i in range(copies)) + "\nSummarise the notes above in detail:\n"


# --------------------------------------------------------------------------- #
# The machine
# --------------------------------------------------------------------------- #

def nvidia(query: str, kind: str = "gpu") -> list[list[str]]:
    try:
        out = subprocess.run(["nvidia-smi", f"--query-{kind}={query}", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [[cell.strip() for cell in line.split(",")] for line in out.splitlines() if line.strip()]


def gpu_memory() -> tuple[int, int]:
    """(free MB, total MB) of the first GPU; (0, 0) without nvidia-smi."""
    rows = nvidia("memory.free,memory.total")
    return (int(rows[0][0]), int(rows[0][1])) if rows else (0, 0)


def compute_apps() -> list[dict]:
    return [{"pid": int(row[0]), "name": row[1], "mb": int(row[2])} for row in
            nvidia("pid,process_name,used_memory", "compute-apps") if len(row) >= 3 and row[0].isdigit()]


def process_vram_mb(pid: int) -> int:
    return sum(app["mb"] for app in compute_apps() if app["pid"] == pid)


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def default_binary() -> str:
    """The llama-server CarlEgid would use: llamacpp.binary, else the build that suits this GPU (builds.py)."""
    import shutil

    from engine.core.settings import LlamaCppSettings
    from engine.llm.backends.llamacpp import process
    from engine.llm.backends.llamacpp.hardware import hardware

    settings = LlamaCppSettings()
    try:
        from engine.core.settings import load_raw_config
        raw = load_raw_config(Path(os.environ.get("CARLEGID_CONFIG", ROOT / "config" / "settings.yaml")))
        known = {key: value for key, value in (raw.get("llamacpp") or {}).items() if hasattr(settings, key)}
        settings = replace(settings, **known)
    except Exception as exc:                          # the defaults: the builds on the PATH and ~/.local/opt
        print(f"settings not read ({exc}): llama.cpp defaults", file=sys.stderr)
    configured = process.find_binary(settings.binary, shutil.which) if settings.binary else None
    found = hardware(settings, shutil.which, tuple(process.CONVENTIONAL_BINARIES), configured)
    return configured or (found.choice.build.path if found.choice.build else "")


def server_env(binary: str, hide_gpu: bool = False) -> dict:
    env = dict(os.environ)
    folder = str(Path(binary).resolve().parent)       # a release build's (or Ollama's) libraries beside it
    env["LD_LIBRARY_PATH"] = os.pathsep.join(p for p in (folder, env.get("LD_LIBRARY_PATH", "")) if p)
    if hide_gpu:
        env["CUDA_VISIBLE_DEVICES"] = ""
    return env


def read_features(binary: str):
    done = subprocess.run([binary, "--help"], capture_output=True, text=True, timeout=60,
                          env=server_env(binary, hide_gpu=True))
    return parse_help(done.stdout + done.stderr)


# --------------------------------------------------------------------------- #
# The commands
# --------------------------------------------------------------------------- #

def commands(binary: str, gguf: str, features, port: int, context: int, cache_type: str, free_mb: int,
             reserve_mb: int, arms: list[str]) -> dict[str, dict]:
    """{arm: {args, cpu_layers, cpu_set, plan}}: CarlEgid's plan, and the old rule (the loop ignored) for comparison."""
    profile = profile_from_show(Path(gguf).stem, as_show(gguf), os.path.getsize(gguf))
    old = replace(profile, layer_runs=[])
    plans = {}
    for arm in arms:
        model = profile if arm == "planned" else old
        cpu = plan_cpu_moe(model, free_mb, context, cache_type, reserve_mb)
        if cpu is None:
            plans[arm] = {"error": "attention and KV cache do not fit in the VRAM", "cpu_layers": None}
            continue
        args = build_server_args(binary, model, host="127.0.0.1", port=port, context=context, cpu_moe_layers=cpu,
                                 features=features, cache_type=cache_type, flash_attn=True, parallel=1)
        if arm == "planned":
            args += op_offload_args("auto", features, model, cpu, free_mb, context, cache_type, reserve_mb)
        elif arm == "prefix-noop" and features.has("--no-op-offload"):
            args += ["--no-op-offload"]
        plans[arm] = {"args": args, "cpu_layers": cpu, "cpu_set": placement.describe(model, cpu),
                      "gpu_expert_mb": placement.gpu_expert_bytes(model, cpu) >> 20}
    return {"profile": {"architecture": profile.architecture, "blocks": profile.block_count,
                        "layer_runs": profile.layer_runs, "dense_mb": profile.dense_bytes >> 20,
                        "expert_mb": [size >> 20 for size in profile.expert_bytes]}, "arms": plans}


# --------------------------------------------------------------------------- #
# One server
# --------------------------------------------------------------------------- #

def post(port: int, body: dict, timeout: float = 900) -> dict:
    request = urllib.request.Request(f"http://127.0.0.1:{port}/completion", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read())


def wait_ready(server: subprocess.Popen, port: int, timeout_s: float) -> float | None:
    start = time.monotonic()
    while time.monotonic() - start < timeout_s:
        if server.poll() is not None:
            return None
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as response:
                if response.status == 200:
                    return time.monotonic() - start
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(0.5)
    return None


def stop(server: subprocess.Popen) -> None:
    if server.poll() is not None:
        return
    try:
        os.killpg(server.pid, signal.SIGTERM)
        server.wait(30)
    except subprocess.TimeoutExpired:
        os.killpg(server.pid, signal.SIGKILL)
        server.wait(10)
    except ProcessLookupError:
        pass


def run_arm(arm: str, plan: dict, port: int, runs: int, tokens: int, log: Path, startup_s: float) -> dict:
    result = {k: v for k, v in plan.items() if k != "args"} | {"command": plan["args"]}
    with open(log, "wb") as out:
        server = subprocess.Popen(plan["args"], stdout=out, stderr=subprocess.STDOUT, start_new_session=True,
                                  env=server_env(plan["args"][0]))
    try:
        load_s = wait_ready(server, port, startup_s)
        if load_s is None:
            tail = log.read_text(errors="replace").splitlines()[-6:]
            return result | {"started": False, "log_tail": tail}
        result |= {"started": True, "load_s": round(load_s, 1), "vram_mb_loaded": process_vram_mb(server.pid)}
        body = {"prompt": prompt_text(), "n_predict": tokens, "temperature": 0, "cache_prompt": False, "seed": 0}
        post(port, dict(body, n_predict=8))                            # warm-up (not counted)
        samples = []
        for _ in range(runs):
            timings = post(port, body).get("timings") or {}
            samples.append({key: timings.get(key) for key in
                            ("prompt_n", "prompt_per_second", "predicted_n", "predicted_per_second")})
        prompt = [s["prompt_per_second"] for s in samples if s["prompt_per_second"]]
        decode = [s["predicted_per_second"] for s in samples if s["predicted_per_second"]]
        return result | {"samples": samples, "vram_mb_after": process_vram_mb(server.pid),
                         "prompt_tps": round(statistics.median(prompt), 1) if prompt else None,
                         "decode_tps": round(statistics.median(decode), 2) if decode else None}
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return result | {"error": f"{type(exc).__name__}: {exc}"}
    finally:
        stop(server)
        time.sleep(3)                                  # the VRAM is given back before the next arm


# --------------------------------------------------------------------------- #

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--gguf", default=DEFAULT_GGUF)
    parser.add_argument("--binary", default="", help="llama-server ('' = the one CarlEgid would use)")
    parser.add_argument("--port", type=int, default=8783)
    parser.add_argument("--context", type=int, default=16384)
    parser.add_argument("--cache-type", default="q8_0")
    parser.add_argument("--arms", default=",".join(ARMS))
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--tokens", type=int, default=128)
    parser.add_argument("--free-mb", type=int, default=0, help="VRAM the plan counts (0 = nvidia-smi's free now)")
    parser.add_argument("--total-mb", type=int, default=0, help="the GPU's VRAM (0 = nvidia-smi)")
    parser.add_argument("--reserve-mb", type=int, default=0, help="0 = CarlEgid's automatic reserve")
    parser.add_argument("--startup-s", type=float, default=600)
    parser.add_argument("--dry-run", action="store_true", help="print the plans and commands, start nothing")
    parser.add_argument("--allow-busy", action="store_true", help="run with other compute processes on the GPU")
    args = parser.parse_args(argv)

    gguf = os.path.expanduser(args.gguf)
    arms = [arm.strip() for arm in args.arms.split(",") if arm.strip()]
    if not os.path.isfile(gguf) or any(arm not in ARMS for arm in arms):
        parser.error(f"--gguf must be a file and --arms among {', '.join(ARMS)}")
    if args.port not in PORTS:
        parser.error("--port must be in 8783-8789 (8770-8779 belong to the running CarlEgid)")
    binary = args.binary or default_binary()
    if not binary or not os.access(binary, os.X_OK):
        parser.error(f"no usable llama-server ({binary or 'none found'}): pass --binary")
    free_mb, total_mb = gpu_memory()
    free_mb, total_mb = args.free_mb or free_mb, args.total_mb or total_mb
    if not free_mb or not total_mb:
        parser.error("the VRAM is unknown (no nvidia-smi): pass --free-mb and --total-mb")
    reserve_mb = args.reserve_mb or auto_reserve_mb(total_mb)
    features = read_features(binary)
    planned = commands(binary, gguf, features, args.port, args.context, args.cache_type, free_mb, reserve_mb, arms)
    report = {"gguf": gguf, "binary": binary, "port": args.port, "context": args.context, "free_mb": free_mb,
              "total_mb": total_mb, "reserve_mb": reserve_mb, **planned}
    for arm, plan in planned["arms"].items():
        print(f"[{arm}] experts of {plan.get('cpu_layers')} layers in RAM ({plan.get('cpu_set') or '-'}), "
              f"{plan.get('gpu_expert_mb', 0)} MB of experts on the GPU")
        print("   " + " ".join(plan.get("args") or [plan.get("error", "")]))
    if args.dry_run:
        return 0
    busy = compute_apps()
    if busy and not args.allow_busy:
        print(f"the GPU is in use ({busy}): refused (--allow-busy to go on)", file=sys.stderr)
        return 2
    if not port_free(args.port):
        print(f"port {args.port} is taken: choose another in 8783-8789", file=sys.stderr)
        return 2
    stamp = time.strftime("%Y%m%d-%H%M%S")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for arm, plan in planned["arms"].items():
        if "args" not in plan:
            continue
        print(f"[{arm}] starting ...", flush=True)
        plan.update(run_arm(arm, plan, args.port, args.runs, args.tokens, OUT_DIR / f"{stamp}-{arm}.log",
                            args.startup_s))
        print(f"[{arm}] started={plan.get('started')} load_s={plan.get('load_s')} vram={plan.get('vram_mb_after')} MB "
              f"prompt={plan.get('prompt_tps')} tok/s decode={plan.get('decode_tps')} tok/s {plan.get('error', '')}",
              flush=True)
    out = OUT_DIR / f"{stamp}.json"
    out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"written {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
