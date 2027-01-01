"""
Chat serving speed, the same model, prompts and machine on every server (the scoreboard against Unsloth Studio):

  ollama      Ollama's own /api/chat (the model by its Ollama name)
  raw         a plain llama-server started here (-ngl 99, flash attention, --jinja): the floor any layer adds to
  carlegid    CarlEgid's llama.cpp backend in this process (llamacpp.local_models, its own flags, its own Python
              layer), the same GGUF
  openai      any OpenAI-compatible server already running (Unsloth Studio): --openai-url, --openai-key, its model
  raw-mtp, carlegid-mtp
              raw / carlegid with the multi-token-prediction head inside the GGUF as the draft (--spec-type
              draft-mtp; carlegid: the local model's draft {type: mtp}; --mtp-n-max sets --spec-draft-n-max): MTP on
              against MTP off on the same GGUF (a GGUF without the head: llama-server refuses it, carlegid logs it and
              runs without)

Each scenario runs once to warm up, then --repeats times; temperature 0, thinking off, the same seed:

  short       a one-line question, up to --max-tokens tokens
  long        a ~3,000-token document and a question about it (the prompt reading speed)
  tool        a question that needs a tool: whether the model calls it well, then the follow-up with the tool's
              answer, and how many prompt tokens that follow-up had to read again (re-processing after tool use)

Measured by the client: time to the first token, the answer's tokens per second after it, the whole time; by the
server when it says it (llama-server timings, Ollama durations): prompt tokens read and cached. Nothing is
downloaded: the GGUF is the Ollama blob (or --gguf). Ports: the raw server listens on 8784, CarlEgid's on 8785
(--carlegid-port): staging's 8783-8785, never 8770-8779 nor the app's own 8780-8782 / 8786 / 8789.

    python scripts/bench/serve_speed_bench.py --model qwen3.5:9b --targets ollama,raw,carlegid --repeats 3
    flock <gpu.lock> python scripts/bench/serve_speed_bench.py --model qwen3.5:9b \
        --gguf ~/00_MODELLI_LLM/Qwen3.5-9B-MTP/Qwen3.5-9B-Q4_K_M.gguf \
        --targets ollama,raw,raw-mtp,carlegid,carlegid-mtp --scenarios short,long --repeats 3
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

OLLAMA = "http://127.0.0.1:11434"
RAW_PORT = 8784
CARLEGID_PORT = 8785
SEED = 42
TOOLS = [{"type": "function", "function": {
    "name": "get_weather", "description": "The current weather of a city.",
    "parameters": {"type": "object", "properties": {"city": {"type": "string", "description": "The city name"}},
                   "required": ["city"]}}}]
QUESTIONS = ("why the sky is blue", "how a refrigerator keeps food cold", "why bread rises", "how tides work",
             "why metals conduct electricity", "how a compass finds north", "why leaves change colour in autumn",
             "how a bicycle stays upright", "why the sea is salty", "how vaccines train the immune system",
             "why ice floats on water", "how an electric motor turns")
CITIES = ("Turin", "Milan", "Lyon", "Porto", "Graz", "Ghent", "Bergen", "Krakow", "Seville", "Utrecht", "Bilbao",
          "Basel")


def document(seed: int) -> str:
    """A ~5,000-token report whose numbers change with `seed`: no two requests share a prompt prefix."""
    return " ".join(
        f"Section {i}. The warehouse in district {(i + seed) % 17} received {100 + i * 7 + seed} crates of part "
        f"{chr(65 + (i + seed) % 26)}-{i}, inspected by team {(i + seed) % 5}; {(i + seed) % 3} crates were damaged "
        f"and sent back on day {(i + seed) % 28 + 1}." for i in range(1, 121))


def scenario(name: str, n: int) -> list[dict]:
    """Request n of a scenario: every request differs from the start (no prompt cache, no answer replayed by an
    n-gram draft), and all requests of a scenario have the same shape and size."""
    if name == "short":                           # n < 0: the warm-ups, never one of the measured questions
        question = QUESTIONS[n % len(QUESTIONS)] if n >= 0 else f"how rainbows form (take {-n} drops)"
        return [{"role": "user", "content": f"Explain in three sentences {question}."}]
    if name == "long":
        return [{"role": "user", "content": document(n) + "\n\nHow many crates did section 77 receive, and which "
                                                           "team inspected them? Answer in one sentence."}]
    city = CITIES[n % len(CITIES)]
    return [{"role": "system", "content": f"You are a helpful assistant (session {n}). Use the tools when they help."},
            {"role": "user", "content": f"What is the weather in {city} right now?"}]


SCENARIOS = ("short", "long", "tool")
TOOL_ANSWER = json.dumps({"temperature_c": 7, "sky": "cloudy", "wind_kmh": 12})


@dataclass
class Sample:
    ttft_s: float
    total_s: float
    tokens: int
    prompt_tokens: int = 0
    prompt_read: int | None = None            # prompt tokens the server had to process (None = not said)
    tool_calls: list | None = None
    server_tps: float | None = None           # the decode speed the server measured itself
    gpu: dict | None = None                   # temperature and SM clock just before the request

    @property
    def decode_tps(self) -> float:
        span = self.total_s - self.ttft_s
        return (self.tokens - 1) / span if self.tokens > 1 and span > 0 else 0.0

    def to_dict(self) -> dict:
        return {"ttft_s": round(self.ttft_s, 4), "total_s": round(self.total_s, 4), "tokens": self.tokens,
                "decode_tps": round(self.decode_tps, 2), "prompt_tokens": self.prompt_tokens,
                "prompt_read": self.prompt_read, "tool_calls": self.tool_calls,
                "server_tps": None if self.server_tps is None else round(self.server_tps, 2), "gpu": self.gpu}


# --------------------------------------------------------------------------- the servers


class OpenAITarget:
    """An OpenAI-compatible /v1/chat/completions server (llama-server, Unsloth Studio)."""

    def __init__(self, base_url: str, model: str, key: str = "", extra: dict | None = None):
        self.base_url, self.model, self.extra = base_url.rstrip("/"), model, dict(extra or {})
        self.headers = {"Authorization": f"Bearer {key}"} if key else {}

    async def chat(self, messages, tools, max_tokens) -> Sample:
        payload = {"model": self.model, "messages": messages, "stream": True, "temperature": 0, "seed": SEED,
                   "max_tokens": max_tokens, "stream_options": {"include_usage": True},
                   "chat_template_kwargs": {"enable_thinking": False}, **self.extra}
        if tools:
            payload["tools"] = tools
        start, first, tokens, usage, timings, calls = time.perf_counter(), None, 0, {}, {}, {}
        async with httpx.AsyncClient(timeout=600, headers=self.headers) as client, \
                client.stream("POST", f"{self.base_url}/v1/chat/completions", json=payload) as response:
            if response.status_code != 200:
                raise RuntimeError(f"{response.status_code}: {(await response.aread())[:300]!r}")
            async for line in response.aiter_lines():
                if not line.startswith("data:") or line[5:].strip() == "[DONE]":
                    continue
                data = json.loads(line[5:])
                usage, timings = data.get("usage") or usage, data.get("timings") or timings
                for choice in data.get("choices") or []:
                    delta = choice.get("delta") or {}
                    if delta.get("content") or delta.get("tool_calls") or delta.get("reasoning_content"):
                        first = first or time.perf_counter()
                        tokens += 1
                    for call in delta.get("tool_calls") or []:
                        slot = calls.setdefault(call.get("index", 0), {"name": "", "arguments": ""})
                        function = call.get("function") or {}
                        slot["name"] += function.get("name") or ""
                        slot["arguments"] += function.get("arguments") or ""
        end = time.perf_counter()
        tokens = int(usage.get("completion_tokens") or timings.get("predicted_n") or tokens)
        read = timings.get("prompt_n")
        prompt = int(usage.get("prompt_tokens") or (read or 0) + (timings.get("cache_n") or 0))
        return Sample((first or end) - start, end - start, tokens, prompt, None if read is None else int(read),
                      [calls[i] for i in sorted(calls)] or None, timings.get("predicted_per_second"))


class OllamaTarget:
    def __init__(self, model: str, context: int):
        self.model, self.context = model, context

    async def chat(self, messages, tools, max_tokens) -> Sample:
        payload = {"model": self.model, "messages": as_ollama(messages), "stream": True, "think": False,
                   "options": {"temperature": 0, "seed": SEED, "num_predict": max_tokens, "num_ctx": self.context}}
        if tools:
            payload["tools"] = tools
        start, first, final, calls = time.perf_counter(), None, {}, []
        async with httpx.AsyncClient(timeout=600) as client, \
                client.stream("POST", f"{OLLAMA}/api/chat", json=payload) as response:
            async for line in response.aiter_lines():
                if not line.strip():
                    continue
                data = json.loads(line)
                message = data.get("message") or {}
                if message.get("content") or message.get("tool_calls") or message.get("thinking"):
                    first = first or time.perf_counter()
                for call in message.get("tool_calls") or []:
                    function = call.get("function") or {}
                    calls.append({"name": function.get("name", ""),
                                  "arguments": json.dumps(function.get("arguments") or {})})
                if data.get("done") or "error" in data:
                    final = data
            if response.status_code != 200 or "error" in final:
                raise RuntimeError(f"ollama: {final.get('error') or response.status_code}")
        end = time.perf_counter()
        read, count, spent = final.get("prompt_eval_count"), final.get("eval_count"), final.get("eval_duration")
        return Sample((first or end) - start, end - start, int(count or 0), int(read or 0),
                      None if read is None else int(read), calls or None,
                      count / (spent / 1e9) if count and spent else None)


class CarlEgidTarget:
    """CarlEgid's LlamaCppBackend with the GGUF as a local model: its flags, its GPU plan, its Python layer."""

    NAME = "bench-local"

    def __init__(self, gguf: str, mmproj: str, context: int, data_dir: Path, draft: dict | None = None,
                 port: int = CARLEGID_PORT, binary: str = ""):
        from dataclasses import replace

        from engine.core.settings import LlamaCppSettings
        from engine.llm.backends.llamacpp.backend import LlamaCppBackend
        from engine.llm.backends.ollama_client import OllamaClient

        entry = {"gguf": gguf, **({"mmproj": mmproj} if mmproj else {}), **({"draft": draft} if draft else {})}
        settings = replace(LlamaCppSettings(), local_models={self.NAME: entry}, context=context, idle_timeout_s=3600,
                           port=port, **({"binary": binary} if binary else {}))
        self.backend = LlamaCppBackend(settings, OllamaClient(OLLAMA), data_dir, default_context=context)

    async def chat(self, messages, tools, max_tokens) -> Sample:
        start, first, final = time.perf_counter(), None, {}
        options = {"temperature": 0, "seed": SEED, "num_predict": max_tokens}
        async for chunk in self.backend.chat_stream(self.NAME, messages, tools, False, options):
            message = chunk.get("message") or {}
            if not chunk.get("done") and (message.get("content") or message.get("thinking")):
                first = first or time.perf_counter()
            if chunk.get("done"):
                final = chunk
        end = time.perf_counter()
        calls = [{"name": (c.get("function") or {}).get("name", ""),
                  "arguments": json.dumps((c.get("function") or {}).get("arguments") or {})}
                 for c in (final.get("message") or {}).get("tool_calls") or []]
        if calls and first is None:
            first = end                                   # a tool call arrives whole at the end of the stream
        read, count, spent = final.get("prompt_new_tokens"), final.get("eval_count"), final.get("eval_duration")
        return Sample((first or end) - start, end - start, int(count or 0), int(final.get("prompt_eval_count") or 0),
                      None if read is None else int(read), calls or None,
                      count / (spent / 1e9) if count and spent else None)

    async def close(self) -> None:
        await self.backend.shutdown()


# --------------------------------------------------------------------------- helpers


def ollama_blob(model: str) -> tuple[str, str]:
    """The GGUF (and projector) Ollama keeps for `model` (read only, in place)."""
    shown = httpx.post(f"{OLLAMA}/api/show", json={"model": model}, timeout=30).json()
    paths = [line.split(" ", 1)[1].strip() for line in shown.get("modelfile", "").splitlines()
             if line.startswith("FROM ") and "/blobs/" in line]
    return (paths[0] if paths else "", paths[1] if len(paths) > 1 else "")


def as_ollama(messages: list[dict]) -> list[dict]:
    """Ollama wants a tool call's arguments as an object, not the JSON text the OpenAI format carries."""
    out = []
    for message in messages:
        calls = message.get("tool_calls")
        if calls:
            message = {**message, "tool_calls": [
                {"function": {"name": c["function"]["name"], "arguments": json.loads(c["function"]["arguments"])}}
                for c in calls]}
        out.append(message)
    return out


def gpu_state() -> dict:
    query = "temperature.gpu,clocks.sm,power.draw,utilization.gpu"
    try:
        out = subprocess.run(["nvidia-smi", f"--query-gpu={query}", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10).stdout.split(",")
        return {"temp_c": int(out[0]), "sm_mhz": int(out[1]), "power_w": float(out[2]), "util": int(out[3])}
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return {}


def wait_for_cool(limit_c: int, max_wait_s: float) -> dict:
    """Waits (up to max_wait_s) until the card is at or below limit_c: a hot laptop GPU halves its clock."""
    deadline = time.time() + max_wait_s
    while True:
        state = gpu_state()
        if not state or state["temp_c"] <= limit_c or time.time() > deadline:
            return state
        time.sleep(5)


def foreign_load() -> list[str]:
    """What else uses Ollama right now (a model loaded that this bench did not load)."""
    try:
        return [m["name"] for m in httpx.get(f"{OLLAMA}/api/ps", timeout=10).json().get("models", [])]
    except httpx.HTTPError:
        return []


def unload_ollama() -> None:
    """Every model Ollama holds leaves the GPU, so each server is measured on a free card."""
    for model in httpx.get(f"{OLLAMA}/api/ps", timeout=10).json().get("models", []):
        httpx.post(f"{OLLAMA}/api/generate", json={"model": model["name"], "keep_alive": 0}, timeout=60)


def gpu_used_mb() -> int:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10).stdout
        return int(out.split()[0])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return -1


def start_raw(binary: str, gguf: str, context: int, log: Path, extra: list[str] | None = None) -> subprocess.Popen:
    command = [binary, "-m", gguf, "-ngl", "99", "-c", str(context), "-fa", "on", "--jinja", "--parallel", "1",
               "--host", "127.0.0.1", "--port", str(RAW_PORT), "--no-webui", *(extra or [])]
    process = subprocess.Popen(command, stdout=log.open("w"), stderr=subprocess.STDOUT)
    deadline = time.time() + 300
    while time.time() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"llama-server exited: see {log}")
        try:
            if httpx.get(f"http://127.0.0.1:{RAW_PORT}/health", timeout=2).status_code == 200:
                return process
        except httpx.HTTPError:
            pass
        time.sleep(1)
    process.terminate()
    raise RuntimeError("llama-server did not become ready in 300 s")


def mtp_args(n_max: int) -> list[str]:
    """The MTP head inside the GGUF as the draft (llama.cpp b13043+: no --model-draft)."""
    return ["--spec-type", "draft-mtp"] + (["--spec-draft-n-max", str(n_max)] if n_max > 0 else [])


def summary(samples: list[Sample]) -> dict:
    def median(values):
        values = [v for v in values if v is not None]
        return round(statistics.median(values), 4) if values else None
    return {"ttft_s": median([s.ttft_s for s in samples]), "decode_tps": median([s.decode_tps for s in samples]),
            "server_tps": median([s.server_tps for s in samples]),
            "temp_c": median([(s.gpu or {}).get("temp_c") for s in samples]),
            "sm_mhz": median([(s.gpu or {}).get("sm_mhz") for s in samples]),
            "total_s": median([s.total_s for s in samples]), "tokens": median([s.tokens for s in samples]),
            "prompt_tokens": median([s.prompt_tokens for s in samples]),
            "prompt_read": median([s.prompt_read for s in samples]), "n": len(samples)}


def tool_follow_up(messages: list[dict], calls: list[dict]) -> list[dict]:
    """The conversation after the model's tool call, with the tool's answer."""
    tool_calls = [{"id": f"call_{i}", "type": "function",
                   "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}} for i, c in enumerate(calls)]
    return [*messages, {"role": "assistant", "content": "", "tool_calls": tool_calls},
            *({"role": "tool", "tool_call_id": f"call_{i}", "name": c["name"], "content": TOOL_ANSWER}
              for i, c in enumerate(calls))]


def good_call(calls: list | None, city: str) -> bool:
    if not calls or calls[0]["name"] != "get_weather":
        return False
    try:
        return city.lower() in str(json.loads(calls[0]["arguments"] or "{}").get("city", "")).lower()
    except (json.JSONDecodeError, AttributeError):
        return False


async def measure(target, scenarios: list[str], repeats: int, max_tokens: int, offset: int, cool: tuple) -> dict:
    results: dict = {}
    for name in scenarios:
        tools = TOOLS if name == "tool" else None
        await target.chat(scenario(name, -1 - offset), tools, max_tokens)     # warm-up (load, compile)
        samples, follow, good = [], [], 0
        for n in range(offset, offset + repeats):
            messages, state = scenario(name, n), wait_for_cool(*cool)
            sample = await target.chat(messages, tools, max_tokens)
            sample.gpu = state
            samples.append(sample)
            if name == "tool":
                good += good_call(sample.tool_calls, CITIES[n % len(CITIES)])
                if sample.tool_calls:
                    after = await target.chat(tool_follow_up(messages, sample.tool_calls), tools, max_tokens)
                    after.gpu = gpu_state()
                    follow.append(after)
        results[name] = {"summary": summary(samples), "samples": [s.to_dict() for s in samples]}
        if name == "tool":
            results[name]["good_calls"] = f"{good}/{repeats}"
            results["tool_follow_up"] = {"summary": summary(follow), "samples": [s.to_dict() for s in follow]}
    return results


def table(report: dict) -> str:
    lines = ["| target | scenario | TTFT s | decode tok/s | server tok/s | total s | tokens | prompt | prompt read "
             "| tool calls | °C | SM MHz |", "|" + " --- |" * 12]
    for target, results in report["targets"].items():
        if "error" in results:
            lines.append(f"| {target} | error: {results['error'][:80]} |" + " |" * 10)
            continue
        for part, result in results.items():
            if not isinstance(result, dict) or "summary" not in result:
                continue
            s = result["summary"]
            lines.append(f"| {target} | {part} | {s['ttft_s']} | {s['decode_tps']} | {s['server_tps']} | "
                         f"{s['total_s']} | {s['tokens']} | {s['prompt_tokens']} | {s['prompt_read']} | "
                         f"{result.get('good_calls', '')} | {s['temp_c']} | {s['sm_mhz']} |")
    return "\n".join(lines)


async def run(args) -> dict:
    gguf, mmproj = (args.gguf, args.mmproj) if args.gguf else ollama_blob(args.model)
    if not gguf and {"raw", "carlegid"} & set(args.targets):
        raise SystemExit(f"no GGUF for {args.model}: pass --gguf")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    report = {"model": args.model, "gguf": gguf, "context": args.context, "repeats": args.repeats,
              "passes": args.passes, "max_tokens": args.max_tokens, "date": time.strftime("%Y-%m-%d %H:%M"),
              "cool_c": args.cool_c, "targets": {}, "passes_detail": [], "foreign_ollama": []}
    cool = (args.cool_c, args.cool_wait_s)
    for number in range(args.passes):                    # pass 2 runs the targets in reverse: heat is shared out
        order = args.targets if number % 2 == 0 else list(reversed(args.targets))
        for name in order:
            unload_ollama()
            await asyncio.sleep(3)
            if foreign_load():                           # another program loaded a model meanwhile: noted
                report["foreign_ollama"].append({"pass": number, "target": name, "models": foreign_load()})
            target, process = None, None
            try:
                if name == "ollama":
                    target = OllamaTarget(args.model, args.context)
                elif name in ("raw", "raw-mtp"):
                    process = start_raw(args.binary, gguf, args.context, out / f"{name}_llama_server_{number}.log",
                                        mtp_args(args.mtp_n_max) if name == "raw-mtp" else None)
                    target = OpenAITarget(f"http://127.0.0.1:{RAW_PORT}", args.model)
                elif name in ("carlegid", "carlegid-mtp"):
                    draft = {"type": "mtp", "n_max": args.mtp_n_max} if name == "carlegid-mtp" else None
                    target = CarlEgidTarget(gguf, "", args.context, out / f"{name}_data_{number}", draft,
                                            args.carlegid_port, args.binary)
                elif name == "openai":
                    target = OpenAITarget(args.openai_url, args.openai_model or args.model, args.openai_key)
                result = await measure(target, args.scenarios, args.repeats, args.max_tokens,
                                       number * args.repeats, cool)
            except Exception as exc:                                         # one server failing ends only its row
                result = {"error": f"{type(exc).__name__}: {exc}"}
            finally:
                if isinstance(target, CarlEgidTarget):
                    await target.close()
                if process is not None:
                    process.terminate()
                    process.wait(timeout=60)
            report["passes_detail"].append({"pass": number, "target": name, "result": result})
            print(f"pass {number} {name}: done", flush=True)
    report["targets"] = merge(report["passes_detail"])
    return report


def merge(passes: list[dict]) -> dict:
    """The passes of each target joined: one summary over all its samples."""
    joined: dict = {}
    for entry in passes:
        result, target = entry["result"], joined.setdefault(entry["target"], {})
        if "error" in result:
            target.setdefault("error", result["error"])
            continue
        for name, part in result.items():
            slot = target.setdefault(name, {"samples": []})
            slot["samples"] += part["samples"]
            if "good_calls" in part:
                good, total = (int(x) for x in part["good_calls"].split("/"))
                before = [int(x) for x in slot.get("good_calls", "0/0").split("/")]
                slot["good_calls"] = f"{before[0] + good}/{before[1] + total}"
    for target in joined.values():
        for name, slot in target.items():
            if isinstance(slot, dict):
                slot["summary"] = summary([Sample(**{k: v for k, v in s.items() if k != "decode_tps"})
                                           for s in slot["samples"]])
    return joined


def main(argv: list[str] | None = None) -> int:
    from engine.llm.backends.llamacpp.builds import choose_build, discover_builds
    from engine.llm.backends.llamacpp.accelerators import detect_accelerators
    from engine.llm.backends.llamacpp.host_probe import HostProbe

    probe = HostProbe()
    found = choose_build(discover_builds([], probe), detect_accelerators(probe)).build
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", default="qwen3.5:9b", help="the Ollama name (its blob is the GGUF)")
    parser.add_argument("--gguf", default="")
    parser.add_argument("--mmproj", default="")
    parser.add_argument("--binary", default=found.path if found else "llama-server")
    parser.add_argument("--targets", type=lambda v: v.split(","), default=["ollama", "raw", "carlegid"])
    parser.add_argument("--scenarios", type=lambda v: v.split(","), default=list(SCENARIOS))
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--passes", type=int, default=2, help="pass 2 runs the targets in reverse order")
    parser.add_argument("--cool-c", type=int, default=72, help="wait before each request until the GPU is this cool")
    parser.add_argument("--cool-wait-s", type=float, default=180)
    parser.add_argument("--max-tokens", type=int, default=256)
    parser.add_argument("--context", type=int, default=16384)
    parser.add_argument("--openai-url", default="http://127.0.0.1:8888")
    parser.add_argument("--openai-key", default=os.environ.get("BENCH_OPENAI_KEY", ""))
    parser.add_argument("--openai-model", default="")
    parser.add_argument("--mtp-n-max", type=int, default=0, help="raw-mtp / carlegid-mtp: tokens drafted per step "
                        "(0 = llama.cpp's default, 3)")
    parser.add_argument("--carlegid-port", type=int, default=CARLEGID_PORT)
    parser.add_argument("--out", default=str(ROOT / "data" / "bench" / "serve_speed" / time.strftime("%Y%m%d-%H%M")))
    args = parser.parse_args(argv)
    report = asyncio.run(run(args))
    out = Path(args.out)
    (out / "report.json").write_text(json.dumps(report, indent=1))
    (out / "report.md").write_text(table(report) + "\n")
    print(table(report))
    print(f"\n{out / 'report.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
