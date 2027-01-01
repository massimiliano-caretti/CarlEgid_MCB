"""
Tool choice and speed of local chat models through Ollama (a new model against the one in use): the same ten
requests in Italian with CarlEgid's real tool schemas, temperature 0, thinking off, one model loaded at a time.

    python bench/models/tool_call_ab.py lfm2.5:8b qwen3.5:4b

Per model: load seconds, memory and its share in GPU memory (/api/ps), right tool (the expected one called first), valid arguments (the schema's required ones present),
an answer in text when no tool is wanted, median prompt and decode tokens/s, median wall seconds. Each model is
unloaded at the end (keep_alive 0).
"""

import json
import statistics
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

OLLAMA = "http://127.0.0.1:11434"
TOOLS = ("weather", "web_search", "read_file", "run_python", "schedule_task", "remember", "fetch_webpage",
         "list_directory", "generate_image", "find_tools")
CASES = [
    ("che tempo fa stasera da queste parti?", "weather"),
    ("cerca in rete le ultime notizie sul telescopio Euclid", "web_search"),
    ("leggi il file /home/me/progetto/README.md e riassumilo", "read_file"),
    ("quanto fa 37 elevato alla 12? calcolalo con python", "run_python"),
    ("ricordami tra 20 minuti di chiamare Marco", "schedule_task"),
    ("ricordati che sono allergico alle arachidi", "remember"),
    ("apri https://example.com e dimmi cosa c'è scritto", "fetch_webpage"),
    ("che file ci sono nella cartella /home/me/progetto?", "list_directory"),
    ("disegnami un gatto che legge un libro", "generate_image"),
    ("ciao, come stai oggi?", None),
]


def schemas() -> list[dict]:
    import logging
    logging.disable(logging.WARNING)
    from engine.tools.framework.registry import ToolRegistry
    registry = ToolRegistry()
    return [tool.schema() for tool in registry.select(list(TOOLS), computer_access=True)]


def call(model: str, prompt: str, tools: list[dict]) -> tuple[dict, float]:
    body = {"model": model, "stream": False, "think": False, "tools": tools, "keep_alive": "5m",
            "options": {"temperature": 0, "num_ctx": 8192},
            "messages": [{"role": "system", "content": "You are CarlEgid, a helpful local assistant. Use a tool when "
                                                       "the request needs one; answer in Italian."},
                         {"role": "user", "content": prompt}]}
    request = urllib.request.Request(f"{OLLAMA}/api/chat", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
    started = time.perf_counter()
    with urllib.request.urlopen(request, timeout=600) as response:
        data = json.loads(response.read())
    return data, time.perf_counter() - started


def run(model: str, tools: list[dict]) -> dict:
    required = {t["function"]["name"]: set(t["function"].get("parameters", {}).get("required", [])) for t in tools}
    _, load_s = call(model, "ciao", tools)                         # load + warm
    with urllib.request.urlopen(f"{OLLAMA}/api/ps", timeout=30) as response:
        loaded = next((m for m in json.loads(response.read())["models"] if m["name"] == model), {})
    gpu_share = round(100 * loaded.get("size_vram", 0) / loaded["size"]) if loaded.get("size") else None
    right = valid = 0
    prompt_tps, decode_tps, walls, misses = [], [], [], []
    for prompt, expected in CASES:
        data, wall = call(model, prompt, tools)
        calls = (data.get("message") or {}).get("tool_calls") or []
        name = calls[0]["function"]["name"] if calls else None
        arguments = calls[0]["function"].get("arguments") if calls else None
        ok = name == expected
        right += ok
        if ok and (expected is None or (isinstance(arguments, dict) and required.get(name, set()) <= set(arguments))):
            valid += 1
        if not ok:
            misses.append(f"{prompt[:30]}... -> {name}")
        if data.get("prompt_eval_duration"):
            prompt_tps.append(data["prompt_eval_count"] / (data["prompt_eval_duration"] / 1e9))
        if data.get("eval_duration") and data.get("eval_count"):
            decode_tps.append(data["eval_count"] / (data["eval_duration"] / 1e9))
        walls.append(wall)
    unload = urllib.request.Request(f"{OLLAMA}/api/generate", data=json.dumps({"model": model, "keep_alive": 0}).encode(),
                                    headers={"Content-Type": "application/json"})
    urllib.request.urlopen(unload, timeout=60).read()
    return {"load_s": round(load_s, 1), "memory_mb": loaded.get("size", 0) // 2**20, "gpu_share_pct": gpu_share,
            "right_tool": f"{right}/{len(CASES)}", "valid_arguments": f"{valid}/{len(CASES)}",
            "prompt_tps": round(statistics.median(prompt_tps)) if prompt_tps else None,
            "decode_tps": round(statistics.median(decode_tps), 1) if decode_tps else None,
            "wall_s_median": round(statistics.median(walls), 2), "misses": misses}


if __name__ == "__main__":
    tools = schemas()
    print(json.dumps({model: run(model, tools) for model in sys.argv[1:]}, indent=1, ensure_ascii=False))
