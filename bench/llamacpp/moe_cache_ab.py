"""
A/B of llama-server's --moe-cache-mib (P2-8, TODO item 83): a MoE model whose experts sit on the CPU (--n-cpu-moe),
with and without a GPU cache of the hot experts sized from the VRAM left free after the load.

    python bench/llamacpp/moe_cache_ab.py <llama-server> <gguf> <n-cpu-moe> [context]

Runs one server at a time on a free port, 1 warm-up + RUNS generations of TOKENS tokens at temperature 0 on the same
prompt, and prints the decode / prompt speeds llama-server reports (timings.predicted_per_second / prompt_per_second)
and the VRAM used. Only on a GPU nobody else is using; every server is stopped at the end.
"""

import json
import socket
import statistics
import subprocess
import sys
import time
import urllib.request

RUNS, TOKENS, MARGIN_MIB = 3, 256, 768
PROMPT = ("Write a Python function that parses a CSV file of sensor readings (timestamp, sensor id, value), drops "
          "rows with missing values, computes the hourly mean per sensor and returns a dict. Explain each step.")


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def vram_used() -> int:
    out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
                         capture_output=True, text=True).stdout.split(",")
    return int(out[0])


def vram_total() -> int:
    return int(subprocess.run(["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                              capture_output=True, text=True).stdout.strip())


def post(port: int, body: dict) -> dict:
    request = urllib.request.Request(f"http://127.0.0.1:{port}/completion", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=600) as response:
        return json.loads(response.read())


def run(binary: str, gguf: str, cpu_moe: int, context: int, cache_mib: int) -> dict:
    port = free_port()
    args = [binary, "-m", gguf, "--host", "127.0.0.1", "--port", str(port), "-c", str(context), "-ngl", "999",
            "--n-cpu-moe", str(cpu_moe), "--flash-attn", "on", "--cache-type-k", "q8_0", "--cache-type-v", "q8_0",
            "--parallel", "1", "--no-webui"] + (["--moe-cache-mib", str(cache_mib)] if cache_mib else [])
    server = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.time() + 600
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as response:
                    if response.status == 200:
                        break
            except Exception:
                time.sleep(1)
        used = vram_used()
        body = {"prompt": PROMPT, "n_predict": TOKENS, "temperature": 0, "cache_prompt": False}
        post(port, body)                                                   # warm-up
        decode, prompt = [], []
        for _ in range(RUNS):
            timings = post(port, body)["timings"]
            decode.append(timings["predicted_per_second"])
            prompt.append(timings["prompt_per_second"])
        return {"cache_mib": cache_mib, "vram_used_mib": used, "decode_tps": round(statistics.median(decode), 2),
                "decode_runs": [round(v, 2) for v in decode], "prompt_tps": round(statistics.median(prompt), 1)}
    finally:
        server.terminate()
        try:
            server.wait(30)
        except subprocess.TimeoutExpired:
            server.kill()
        time.sleep(3)


def main() -> None:
    binary, gguf, cpu_moe = sys.argv[1], sys.argv[2], int(sys.argv[3])
    context = int(sys.argv[4]) if len(sys.argv) > 4 else 4096
    base = run(binary, gguf, cpu_moe, context, 0)
    cache = max(0, vram_total() - base["vram_used_mib"] - MARGIN_MIB)
    cached = run(binary, gguf, cpu_moe, context, cache) if cache >= 256 else None
    print(json.dumps({"without": base, "with": cached}, indent=1))


if __name__ == "__main__":
    main()
