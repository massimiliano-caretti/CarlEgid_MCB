"""
A/B of llama-server arguments on the same model and prompts (P3, TODO item 83): e.g. the n-gram speculation
CarlEgid passes (--spec-type ngram-mod) against none.

    python bench/llamacpp/args_ab.py <llama-server> <gguf> '<base args JSON list>' '<variant args JSON list>'

Each side: one server, 1 warm-up, RUNS generations per prompt at temperature 0; prints per prompt the median decode
tokens/s, the wall time and llama-server's draft counters when present. Two prompts: new code, and a rewrite of a
given code block (where repeated text lets n-grams pay). One server at a time, stopped at the end.
"""

import json
import statistics
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from moe_cache_ab import free_port  # noqa: E402

RUNS, TOKENS = 3, 384
CODE = "\n".join(f"def handler_{i}(request, context):\n    value = context.get('k{i}', {i})\n    "
                 f"return {{'id': {i}, 'value': value * 2, 'ok': True}}\n" for i in range(12))
PROMPTS = {
    "new_code": "Write a Python class for an LRU cache with get, put and a capacity, with docstrings and tests.",
    "rewrite": "Rewrite this code exactly, only renaming 'context' to 'ctx' everywhere. Output only the code.\n\n" + CODE,
}


def post(port: int, prompt: str) -> tuple[dict, float]:
    body = {"prompt": prompt, "n_predict": TOKENS, "temperature": 0, "cache_prompt": False}
    request = urllib.request.Request(f"http://127.0.0.1:{port}/completion", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
    started = time.perf_counter()
    with urllib.request.urlopen(request, timeout=900) as response:
        data = json.loads(response.read())
    return data, time.perf_counter() - started


def side(binary: str, gguf: str, extra: list[str]) -> dict:
    port = free_port()
    server = subprocess.Popen([binary, "-m", gguf, "--host", "127.0.0.1", "--port", str(port), "--no-webui",
                               "--parallel", "1", *extra], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(600):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as response:
                    if response.status == 200:
                        break
            except Exception:
                time.sleep(1)
        out = {}
        for name, prompt in PROMPTS.items():
            post(port, prompt)
            decode, wall, drafted, accepted = [], [], 0, 0
            for _ in range(RUNS):
                data, seconds = post(port, prompt)
                timings = data.get("timings") or {}
                decode.append(timings.get("predicted_per_second") or 0)
                wall.append(seconds)
                drafted += int(timings.get("draft_n") or 0)
                accepted += int(timings.get("draft_n_accepted") or 0)
            out[name] = {"decode_tps": round(statistics.median(decode), 2), "wall_s": round(statistics.median(wall), 2),
                         "draft_accept": round(accepted / drafted, 2) if drafted else None}
        return out
    finally:
        server.terminate()
        try:
            server.wait(30)
        except subprocess.TimeoutExpired:
            server.kill()
        time.sleep(3)


if __name__ == "__main__":
    binary, gguf = sys.argv[1], sys.argv[2]
    base, variant = json.loads(sys.argv[3]), json.loads(sys.argv[4])
    print(json.dumps({"base": side(binary, gguf, base), "variant": side(binary, gguf, variant)}, indent=1))
