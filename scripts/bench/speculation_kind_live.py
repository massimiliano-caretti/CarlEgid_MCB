"""
The live part of the speculation-per-turn-kind A/B (scripts/bench/speculation_kind_ab.py): its guards, one llama-server
per block, the requests and their timings. Only `run` without --dry-run reaches this module.
"""

from __future__ import annotations

import glob
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "eval"))
import speculation_kind_ab as ab  # noqa: E402
import speculation_kind_prompts as kit  # noqa: E402

if str(ab.PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(ab.PROJECT_DIR))           # the engine's own helpers (free_port, parse_help)

OLLAMA = "http://127.0.0.1:11434"
PAUSE_CPU_C, RESUME_CPU_C = 85.0, 75.0
PAUSE_GPU_C, RESUME_GPU_C = 80.0, 70.0
POLL_S = 30.0
READY_TIMEOUT_S = 600.0
REQUEST_TIMEOUT_S = 600.0
CHAT_PAUSE_MAX_S = 30 * 60.0
SEED = 42


class ChatStarted(Exception):
    """Somebody's chat started a turn: the block is dropped and run again once every chat is idle."""


def find_binary() -> str:
    """llama-server on the PATH, else the newest b-numbered build under ~/.local/opt/llama.cpp-*."""
    found = shutil.which("llama-server")
    if found:
        return found
    builds = glob.glob(os.path.expanduser("~/.local/opt/llama.cpp-b*/**/llama-server"), recursive=True)
    number = lambda path: int((re.search(r"llama\.cpp-b(\d+)", path) or [0, 0])[1])   # noqa: E731
    return max(builds, key=number) if builds else ""


# --------------------------------------------------------------------------- #
# Guards
# --------------------------------------------------------------------------- #

def other_servers(proc: Path = Path("/proc")) -> list[int]:
    """PIDs of running llama-server processes (CarlEgid's own included: it must be stopped first). Ollama's own runner
    (its program under an ollama folder) is left to ollama_loaded: on the GPU it refuses, CPU-only it does not."""
    pids = []
    for entry in proc.iterdir() if proc.is_dir() else []:
        if entry.name.isdigit():
            try:
                if not (entry / "comm").read_text().strip().startswith("llama-server"):
                    continue
                if b"/ollama/" in (entry / "cmdline").read_bytes().split(b"\0")[0]:
                    continue
                pids.append(int(entry.name))
            except OSError:
                continue
    return pids


def wait_cool(say=print) -> float:
    """Wait while the CPU or the GPU is hot (the owner's campaign pauses then too). Returns the seconds waited."""
    from blueprints_ab import package_temperature
    from harness_ab_heat import gpu_temperature

    waited = 0.0
    while True:
        cpu, gpu = package_temperature(), gpu_temperature()
        hot = (cpu is not None and cpu >= (RESUME_CPU_C if waited else PAUSE_CPU_C)) or \
              (gpu is not None and gpu >= (RESUME_GPU_C if waited else PAUSE_GPU_C))
        if not hot:
            return waited
        if not waited:
            say(f"    hot (CPU {cpu} °C, GPU {gpu} °C): paused until CPU < {RESUME_CPU_C} and GPU < {RESUME_GPU_C}")
        time.sleep(POLL_S)
        waited += POLL_S


def ollama_loaded(client) -> list[str]:
    """The models Ollama holds on the GPU. One held on the CPU only (size_vram 0: an embedding model another app keeps
    warm) shares no VRAM with the A/B, so it neither refuses the start nor is unloaded."""
    try:
        return [str(m.get("name") or m.get("model")) for m in client.get(f"{OLLAMA}/api/ps", timeout=10).json()
                .get("models") or [] if m.get("size_vram") is None or int(m.get("size_vram") or 0) > 0]
    except Exception:
        return []


def start_problems(guard, client, unload: bool, settle_s: float = 10.0) -> list[str]:
    """Why the A/B may not start now. Ollama first: its own runner is a llama-server too, gone once it is unloaded."""
    problems = guard.start_problems()
    if problems:
        return problems
    loaded = ollama_loaded(client)
    if loaded and unload:
        for model in loaded:
            client.post(f"{OLLAMA}/api/generate", json={"model": model, "keep_alive": 0}, timeout=60)
        deadline = time.monotonic() + settle_s
        while ollama_loaded(client) and time.monotonic() < deadline:
            time.sleep(1.0)
        loaded = ollama_loaded(client)
    if loaded:
        problems.append(f"Ollama holds {', '.join(loaded)} (--unload-ollama unloads it)")
    elif other_servers():
        problems.append("a llama-server is running (CarlEgid's own: let its idle timeout stop it, or stop CarlEgid)")
    return problems


# --------------------------------------------------------------------------- #
# One block: a server, a warm-up, the prompts
# --------------------------------------------------------------------------- #

def start_server(command: list[str], log: Path) -> subprocess.Popen:
    with log.open("ab") as handle:                    # the child keeps its own copy of the descriptor
        return subprocess.Popen(command, stdout=handle, stderr=subprocess.STDOUT, start_new_session=True)


def wait_ready(client, base: str, process: subprocess.Popen) -> None:
    deadline = time.monotonic() + READY_TIMEOUT_S
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"llama-server exited with {process.returncode} (see its log)")
        try:
            if client.get(f"{base}/health", timeout=5).status_code == 200:
                return
        except Exception:
            pass
        time.sleep(1.0)
    raise RuntimeError("llama-server not ready in time")


def stop_server(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=60)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=30)


def ask(client, base: str, prompt: kit.Prompt, think: bool, max_tokens: int | None = None) -> dict:
    body = {"messages": [{"role": "user", "content": prompt.text}], "max_tokens": max_tokens or prompt.max_tokens,
            "temperature": 0, "seed": SEED, "stream": False}
    if not think:
        body["chat_template_kwargs"] = {"enable_thinking": False}
    if prompt.kind == kit.TOOL:
        body["tools"] = list(kit.TOOLS)
    started = time.monotonic()
    response = client.post(f"{base}/v1/chat/completions", json=body, timeout=REQUEST_TIMEOUT_S)
    response.raise_for_status()
    data = response.json()
    timings = data.get("timings") or {}
    message = ((data.get("choices") or [{}])[0].get("message") or {})
    calls = [(call.get("function") or {}) for call in message.get("tool_calls") or []]
    answer = json.dumps([message.get("content") or "", calls], sort_keys=True, ensure_ascii=False)
    return {"wall_s": round(time.monotonic() - started, 2), "tokens_per_s": timings.get("predicted_per_second"),
            **{key: timings.get(key) for key in ("predicted_n", "predicted_ms", "prompt_n", "prompt_ms", "draft_n",
                                                  "draft_n_accepted")},
            "answer_sha": hashlib.sha256(answer.encode()).hexdigest()[:12],     # greedy drafts must not change it
            "tool_calls": [call.get("name") for call in calls]}


def run_block(client, guard, block: dict, binary: str, args, out_log: Path) -> list[dict]:
    from engine.llm.backends.llamacpp.server_args import free_port

    port = free_port()
    command = ab.server_command(binary, args.gguf, port, args.context, shlex.split(args.server_args), block["arm"])
    process = start_server(command, out_log)
    base, rows = f"http://127.0.0.1:{port}", []
    try:
        wait_ready(client, base, process)
        ask(client, base, kit.Prompt(kit.CHAT, "warmup", "Say hello."), args.think, max_tokens=16)
        for prompt in kit.prompts():
            if guard.busy():
                raise ChatStarted()
            rows.append({**block, "kind": prompt.kind, "prompt": prompt.name, **ask(client, base, prompt, args.think)})
            print(f"    {block['arm']:>9} {prompt.kind}/{prompt.name}: {rows[-1]['tokens_per_s']} tok/s, "
                  f"drafts {rows[-1]['draft_n_accepted']}/{rows[-1]['draft_n']}")
    finally:
        stop_server(process)
    return rows


def run_live(args, binary: str, out: Path) -> int:
    import httpx

    from coding_bench_env import engine_url
    from harness_ab_guard import ChatGuard, HardCap, RealClock

    from engine.llm.backends.llamacpp.server_args import parse_help

    help_text = subprocess.run([binary, "--help"], capture_output=True, text=True, timeout=60).stdout
    listed = parse_help(help_text).spec_types
    missing = [ab.ARMS[arm][1] for arm in args.arms if ab.ARMS[arm] and ab.ARMS[arm][1] not in listed]
    if missing:
        print(f"refused: {binary} does not list --spec-type {', '.join(missing)}")
        return 2
    clock = RealClock()
    cap = HardCap(clock, args.cap_minutes * 60)
    engine = httpx.Client(timeout=httpx.Timeout(30, connect=10), verify=False)
    client = httpx.Client(timeout=httpx.Timeout(REQUEST_TIMEOUT_S, connect=10))
    guard = ChatGuard(lambda path: engine.get(f"{engine_url()}{path}", timeout=30).json(), clock)
    problems = start_problems(guard, client, args.unload_ollama)
    if problems:
        print("refused: " + "; ".join(problems))
        return 2
    one_block = ab.block_seconds(kit.prompts(), args.assume_gen_tps, args.assume_prefill_tps, args.assume_start_s)
    log = out.with_suffix(".server.log")
    pending = ab.schedule(args.repetitions, args.arms)
    while pending:
        if not cap.allows(one_block):
            print(f"cap reached: {len(pending)} block(s) not run; the result holds the finished ones")
            return 1
        wait_cool()
        block = pending[0]
        print(f"  block rep {block['repetition']} arm {block['arm']} ({cap.remaining() / 60:.0f} min left)")
        try:
            rows = run_block(client, guard, block, binary, args, log)
        except ChatStarted:
            print("    a chat started: server stopped, the block runs again once every chat is idle")
            if guard.wait_idle(CHAT_PAUSE_MAX_S) is None:
                return 1
            continue
        with out.open("a", encoding="utf-8") as handle:
            handle.writelines(json.dumps(row) + "\n" for row in rows)
        pending.pop(0)
    return 0
