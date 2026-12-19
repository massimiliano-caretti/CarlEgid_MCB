"""
RT-11's measure (the owner's go 2026-12-19, the night of 2026-12-20 -> 21): does Qwen3.5-9B as EXL3 3.00 bpw, whole
on the GPU behind TabbyAPI (scripts/launch/tabbyapi_exl3.py), run faster than today's GGUF path (the same model's
GGUF in Ollama, qwen3.5:9b, the model CarlEgid's chats use) at equal answer quality?

    python scripts/bench/exl3_vs_gguf.py --dry-run                     the plan and the checks; nothing on the GPU
    python scripts/bench/exl3_vs_gguf.py --run --out DIR [--facts F] [--gpu-lock F]     GPU: the owner's go
    python scripts/trials/run_all.py --only exl3-vs-gguf --date D       the same through the trials runner (its pause,
                                                                         --free-gpu, the lab's idle run kept away)

The order is A B B A so a drift of the card (heat, clocks) shows: G1 the GGUF in Ollama (speed and the quality set),
its model unloaded (only it: other models are never touched), TabbyAPI started (E1 speed and the quality set, E2
speed), TabbyAPI stopped, G2 the GGUF again (speed). Each block: one warm-up, then --repeats pairs of requests, every
prompt different (no prompt cache, no replayed answer): "decode" a short question answered in up to --max-tokens
tokens, "prefill" a ~5,000-token report and one question about it (scripts/bench/serve_speed_bench.py's prompts).
Temperature 0, thinking off, the same context (16,384) on both servers. The servers' own numbers are kept: Ollama's
prompt_eval / eval durations, TabbyAPI's usage times; the client's wall seconds beside them.

The quality set: QUALITY, 16 short questions with one checkable answer each (written for this bench, no eval data),
asked once per server at temperature 0. "Equal quality" is pre-registered: EXL3 answers at most QUALITY_TOLERANCE
fewer correctly than the GGUF. "Faster" is pre-registered too: EXL3's median decode tokens/s at least FASTER_PCT %
above the GGUF's, its median prefill tokens/s not more than FASTER_PCT % below; GGUF faster when its decode is FASTER_PCT
% above; else the same speed. A diagnostic: no switch is decided here (the owner reads the report).

Refused, before anything is loaded: less than tabbyapi_exl3.NEEDED_FREE_MB (6,500 MB) free on the GPU, counting the
GGUF model's own memory when Ollama already holds it, after waiting up to --vram-wait-min minutes (20) for another
program's model to leave the card by itself (nothing of theirs is unloaded); and again before TabbyAPI starts. Before every request it waits
while the owner pauses the trials (scripts/trials/pause.py: the run's control file) or chats on the live CarlEgid
(scripts/trials/supervise.py gpu_busy_reason); --gpu-lock is taken for the whole run (never with the trials runner's
own lock: run_all.py holds that one). TabbyAPI is always stopped at the end (also on an error or a stop). Writes
DIR/exl3-vs-gguf.json and .txt; --facts the trials runner's facts file.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import signal
import statistics
import sys
import time
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for _folder in (str(ROOT), str(HERE), str(ROOT / "scripts" / "trials"), str(ROOT / "scripts" / "launch")):
    if _folder not in sys.path:
        sys.path.insert(0, _folder)
import tabbyapi_exl3 as tabby  # noqa: E402

NAME = "exl3-vs-gguf"
OLLAMA = "http://127.0.0.1:11434"
GGUF_MODEL = "qwen3.5:9b"
EXL3_MODEL = tabby.MODEL
TABBY_URL = f"http://{tabby.HOST}:{tabby.PORT}"
CONTEXT = tabby.CONTEXT
NEEDED_FREE_MB = tabby.NEEDED_FREE_MB
REPEATS = 5
MAX_TOKENS = 256
QUALITY_MAX_TOKENS = 96
QUALITY_TOLERANCE = 1                    # EXL3 may answer at most this many fewer correctly: "equal quality"
FASTER_PCT = 5.0                         # below this a difference is noise on a laptop GPU
DRIFT_PCT = 10.0                         # G1 against G2 (or E1 against E2): the card drifted
SEED = 42
REQUEST_TIMEOUT_S = 600
PAUSE_POLL_S = 15.0
VRAM_POLL_S = 30.0
VRAM_WAIT_MIN = 20.0                     # how long a short-of-memory card is waited for before the refusal
COOL_C, COOL_WAIT_S = 72, 180

# (id, question, checker): written for this bench; one answer each, checked by rule (no model judges).
QUALITY: tuple[tuple[str, str, str], ...] = (
    ("mul", "What is 17 * 23? Answer with the number only.", r"^\D*391\D*$"),
    ("expr", "Compute (48 / 6) + 3**3. Answer with the number only.", r"^\D*35(\.0+)?\D*$"),
    ("compare", "Which number is larger, 9.11 or 9.9? Answer with the number only.", r"^\s*9\.9\s*\.?\s*$"),
    ("reverse", "Reverse the letters of the word 'stream'. Answer with the reversed word only.", r"(?i)^\W*maerts\W*$"),
    ("py-sort", "What does this Python code print? Answer with the output only.\nprint(sorted([3, 1, 2])[::-1])",
     r"^\W*\[\s*3\s*,\s*2\s*,\s*1\s*\]\W*$"),
    ("py-dict", "What does this Python code print? Answer with the output only.\n"
                "x = {'a': 1}\nx.setdefault('a', 5)\nx.setdefault('b', 7)\nprint(sum(x.values()))", r"^\D*8\D*$"),
    ("json", "Answer with a JSON object only, with the keys \"city\" and \"country\", for this sentence: The Mole "
             "Antonelliana stands in Turin, Italy.", "json:city=turin,country=italy"),
    ("capital", "What is the capital city of Australia? Answer with one word.", r"(?i)^\W*canberra\W*$"),
    ("letters", "How many times does the letter r appear in the word 'strawberry'? Answer with the number only.",
     r"^\D*3\D*$"),
    ("minutes", "How many minutes are there in 2.5 hours? Answer with the number only.", r"^\D*150\D*$"),
    ("count", "A list holds 7 items. You remove 2 of them and then add 5. How many items does it hold? Answer with "
              "the number only.", r"^\D*10\D*$"),
    ("is-even", "Write a Python function is_even(n) that returns True when n is even. Answer with the code only.",
     r"(?s)def\s+is_even\s*\(\s*n\s*\).*(n\s*%\s*2\s*==\s*0|not\s+n\s*%\s*2|n\s*&\s*1\s*==\s*0|n\s*%\s*2\s*!=\s*1)"),
    ("italian", "Translate into Italian: 'good morning'. Answer with the translation only.",
     r"(?i)^\W*buon\s?giorno\W*$"),
    ("symbol", "What is the chemical symbol of sodium? Answer with the symbol only.", r"^\W*Na\W*$"),
    ("alpha", "Sort these words alphabetically and answer with them comma-separated: pear, apple, fig",
     r"(?i)^\W*apple\s*,\s*fig\s*,\s*pear\W*$"),
    ("series", "What is the next number in the series 2, 6, 12, 20, 30? Answer with the number only.",
     r"^\D*42\D*$"),
)


# --------------------------------------------------------------------------- #
# Checks and verdicts (pure: the tests use them directly)
# --------------------------------------------------------------------------- #

def _visible(text: str) -> str:
    """The answer without a thinking block or a code fence (a model may add them although thinking is off)."""
    text = re.sub(r"(?s)<think>.*?</think>", "", text or "")
    text = re.sub(r"```[a-zA-Z]*\n?", "", text)
    return text.strip()


def correct(rule: str, answer: str) -> bool:
    shown = _visible(answer)
    if rule.startswith("json:"):
        wanted = dict(part.split("=", 1) for part in rule[5:].split(","))
        found = re.search(r"(?s)\{.*\}", shown)
        try:
            data = json.loads(found.group(0)) if found else None
        except ValueError:
            return False
        return isinstance(data, dict) and set(data) == set(wanted) and all(
            str(data.get(key, "")).strip().lower() == value for key, value in wanted.items())
    return re.search(rule, shown) is not None


def median(values: list[float]) -> float | None:
    values = [value for value in values if value is not None and value > 0]
    return round(statistics.median(values), 2) if values else None


def pct(new: float | None, old: float | None) -> float | None:
    return round((new - old) / old * 100, 1) if new and old else None


def speed_verdict(gguf: dict, exl3: dict) -> tuple[str, dict]:
    """("exl3_faster" | "gguf_faster" | "same_speed" | "not_measured", the differences in %)."""
    decode, prefill = pct(exl3.get("decode_tps"), gguf.get("decode_tps")), \
        pct(exl3.get("prefill_tps"), gguf.get("prefill_tps"))
    diff = {"decode_pct": decode, "prefill_pct": prefill}
    if decode is None:
        return "not_measured", diff
    if decode >= FASTER_PCT and (prefill is None or prefill >= -FASTER_PCT):
        return "exl3_faster", diff
    if decode <= -FASTER_PCT:
        return "gguf_faster", diff
    return "same_speed", diff


def quality_verdict(gguf: list[dict], exl3: list[dict]) -> tuple[str, dict]:
    good_g, good_e = sum(row["ok"] for row in gguf), sum(row["ok"] for row in exl3)
    if not gguf or not exl3:
        return "not_measured", {"gguf": good_g, "exl3": good_e, "of": len(QUALITY)}
    return ("equal" if good_e >= good_g - QUALITY_TOLERANCE else "worse"), \
        {"gguf": good_g, "exl3": good_e, "of": len(QUALITY), "tolerance": QUALITY_TOLERANCE,
         "same_answer_kind": sum(a["ok"] == b["ok"] for a, b in zip(gguf, exl3))}


def block_summary(samples: list[dict]) -> dict:
    """Medians of a block's measured requests (the warm-up is not in `samples`)."""
    decode = [s for s in samples if s["kind"] == "decode"]
    prefill = [s for s in samples if s["kind"] == "prefill"]
    return {"decode_tps": median([s.get("decode_tps") for s in decode]),
            "prefill_tps": median([s.get("prefill_tps") for s in prefill]),
            "decode_wall_s": median([s.get("wall_s") for s in decode]),
            "prefill_wall_s": median([s.get("wall_s") for s in prefill]),
            "requests": len(samples), "errors": sum(1 for s in samples if s.get("error"))}


def arm_summary(blocks: list[dict]) -> dict:
    samples = [sample for block in blocks for sample in block.get("samples") or []]
    return block_summary(samples)


# --------------------------------------------------------------------------- #
# The two servers
# --------------------------------------------------------------------------- #

def _post(url: str, body: dict, timeout: float = REQUEST_TIMEOUT_S) -> dict:
    import httpx

    response = httpx.post(url, json=body, timeout=timeout)
    response.raise_for_status()
    return response.json()


def _get(url: str, timeout: float = 10) -> dict:
    import httpx

    return httpx.get(url, timeout=timeout).json()


def ask_ollama(messages: list[dict], max_tokens: int, post=_post) -> dict:
    """One request to the GGUF in Ollama (today's path): its own durations give the speeds."""
    started = time.perf_counter()
    data = post(f"{OLLAMA}/api/chat", {"model": GGUF_MODEL, "messages": messages, "stream": False, "think": False,
                                       "keep_alive": "15m", "options": {"temperature": 0, "seed": SEED,
                                                                        "num_ctx": CONTEXT,
                                                                        "num_predict": max_tokens}})
    wall = time.perf_counter() - started
    prompt_n, prompt_ns = int(data.get("prompt_eval_count") or 0), int(data.get("prompt_eval_duration") or 0)
    out_n, out_ns = int(data.get("eval_count") or 0), int(data.get("eval_duration") or 0)
    return {"text": (data.get("message") or {}).get("content") or "", "wall_s": round(wall, 3),
            "prompt_tokens": prompt_n, "completion_tokens": out_n,
            "prefill_tps": round(prompt_n / (prompt_ns / 1e9), 2) if prompt_n and prompt_ns else None,
            "decode_tps": round(out_n / (out_ns / 1e9), 2) if out_n and out_ns else None,
            "load_s": round(int(data.get("load_duration") or 0) / 1e9, 3)}


def _rate(usage: dict, count: str, seconds: str, given: str) -> float | None:
    n, t = usage.get(count), usage.get(seconds)
    if isinstance(n, (int, float)) and isinstance(t, (int, float)) and n and t:
        return round(n / t, 2)
    value = usage.get(given)
    return round(float(value), 2) if isinstance(value, (int, float)) else None


def ask_tabby(messages: list[dict], max_tokens: int, post=_post) -> dict:
    """One request to TabbyAPI (OpenAI chat completions): its usage times give the speeds."""
    started = time.perf_counter()
    data = post(f"{TABBY_URL}/v1/chat/completions",
                {"model": EXL3_MODEL, "messages": messages, "max_tokens": max_tokens, "temperature": 0,
                 "seed": SEED, "stream": False, "enable_thinking": False,
                 "chat_template_kwargs": {"enable_thinking": False}})
    wall = time.perf_counter() - started
    usage = data.get("usage") or {}
    choice = (data.get("choices") or [{}])[0]
    return {"text": (choice.get("message") or {}).get("content") or "", "wall_s": round(wall, 3),
            "prompt_tokens": int(usage.get("prompt_tokens") or 0),
            "completion_tokens": int(usage.get("completion_tokens") or 0),
            "prefill_tps": _rate(usage, "prompt_tokens", "prompt_time", "prompt_tokens_per_sec"),
            "decode_tps": _rate(usage, "completion_tokens", "completion_time", "completion_tokens_per_sec")}


def ollama_model_mb(get=_get) -> int:
    """The GGUF model's VRAM while Ollama holds it (0 when not loaded or Ollama does not answer)."""
    try:
        for model in get(f"{OLLAMA}/api/ps").get("models") or []:
            if str(model.get("name") or model.get("model") or "") in (GGUF_MODEL, f"{GGUF_MODEL}:latest"):
                return int(model.get("size_vram") or 0) // (1024 * 1024)
    except (OSError, ValueError):
        return 0
    except Exception:                                           # noqa: BLE001 - httpx errors: not loaded
        return 0
    return 0


def unload_gguf(post=_post) -> None:
    """Only the GGUF model leaves Ollama (keep_alive 0): every other model stays where it is."""
    try:
        post(f"{OLLAMA}/api/generate", {"model": GGUF_MODEL, "keep_alive": 0}, timeout=120)
    except Exception:                                           # noqa: BLE001 - not loaded: nothing to unload
        pass


def gpu_used_mb() -> int | None:
    import subprocess

    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=20).stdout
        return int(out.split()[0])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


# --------------------------------------------------------------------------- #
# Pause, lock, cooling
# --------------------------------------------------------------------------- #

def run_folder(out: Path | None) -> Path | None:
    """The trials run this bench belongs to: the runner's (its environment), else --out's parent under data/trials."""
    import owner_pause as op

    found = os.environ.get(op.RUN_ENV, "")
    if found:
        return Path(found)
    if out is not None and (ROOT / "data" / "trials") in Path(out).resolve().parents:
        return Path(out).resolve().parent
    return None


def busy_reason(folder: Path | None) -> str:
    """'' when the GPU may be used now: no owner's pause of the trials, no chat on the live CarlEgid, no ComfyUI."""
    import owner_pause as op

    if folder is not None and op.read_control(folder):
        return op.OWNER_REASON
    from supervise import gpu_busy_reason

    return gpu_busy_reason()


def wait_if_paused(busy: Callable[[], str], sleep=time.sleep, log=print) -> float:
    waited, said = 0.0, ""
    while True:
        try:
            reason = busy()
        except Exception:                                       # noqa: BLE001 - a check that fails never blocks
            reason = ""
        if not reason:
            return waited
        if reason != said:
            log(f"waiting: {reason}")
            said = reason
        sleep(PAUSE_POLL_S)
        waited += PAUSE_POLL_S


def take_lock(path: str, log=print):
    if not path:
        return None
    handle = Path(path).expanduser().open("a")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log(f"waiting for the GPU lock {path}")
        fcntl.flock(handle, fcntl.LOCK_EX)
    return handle


def cool() -> dict:
    from serve_speed_bench import wait_for_cool

    return wait_for_cool(COOL_C, COOL_WAIT_S)


# --------------------------------------------------------------------------- #
# The run
# --------------------------------------------------------------------------- #

def prompts(repeats: int, offset: int) -> list[tuple[str, list[dict]]]:
    """(kind, messages) of one block: decode and prefill alternated. The offsets are multiples of 12: every block
    asks the same short questions (serve_speed_bench.QUESTIONS) and reads its own reports (no prefix cache hit)."""
    from serve_speed_bench import scenario

    found = []
    for index in range(repeats):
        found.append(("decode", scenario("short", offset + index)))
        found.append(("prefill", scenario("long", offset + index)))
    return found


def speed_block(name: str, ask, repeats: int, offset: int, max_tokens: int, pause: Callable[[], float],
                cool_down=cool, log=print) -> dict:
    """One block: a warm-up (not counted), then the block's prompts. Waits before each request while paused."""
    block = {"name": name, "samples": [], "paused_s": 0.0}
    from serve_speed_bench import scenario

    block["paused_s"] += pause()
    try:
        warm = ask(scenario("short", -1 - offset), max_tokens)
        block["warmup"] = {k: warm.get(k) for k in ("wall_s", "load_s", "decode_tps") if k in warm}
    except Exception as exc:                                    # noqa: BLE001 - recorded, the block goes on
        block["warmup"] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
    block["vram_mb"] = gpu_used_mb()
    for kind, messages in prompts(repeats, offset):
        block["paused_s"] += pause()
        cool_down()
        try:
            found = ask(messages, max_tokens)
            found.pop("text", None)
            block["samples"].append({"kind": kind, **found})
        except Exception as exc:                                # noqa: BLE001
            block["samples"].append({"kind": kind, "error": f"{type(exc).__name__}: {exc}"[:300]})
    block["summary"] = block_summary(block["samples"])
    log(f"{name}: decode {block['summary']['decode_tps']} tok/s, prefill {block['summary']['prefill_tps']} tok/s")
    return block


def quality_block(ask, pause: Callable[[], float]) -> list[dict]:
    rows = []
    for key, question, rule in QUALITY:
        pause()
        try:
            answer = ask([{"role": "user", "content": question}], QUALITY_MAX_TOKENS).get("text") or ""
        except Exception as exc:                                # noqa: BLE001 - a failed request is a wrong answer
            answer = f"(error {type(exc).__name__})"
        rows.append({"id": key, "ok": correct(rule, answer), "answer": _visible(answer)[:200]})
    return rows


def free_ok(free_mb: int | None, held_mb: int = 0) -> tuple[bool, str]:
    if free_mb is None:
        return False, "nvidia-smi gave no free memory: refused (the GPU cannot be checked)"
    total = free_mb + held_mb
    if total < NEEDED_FREE_MB:
        return False, (f"{free_mb} MB free on the GPU (+{held_mb} MB the GGUF model itself holds) < {NEEDED_FREE_MB} "
                       "MB needed: refused, nothing loaded")
    return True, f"{free_mb} MB free (+{held_mb} MB the GGUF model holds), {NEEDED_FREE_MB} needed"


def wait_vram(check: Callable[[], tuple[bool, str]], wait_min: float, sleep=time.sleep,
              log=print) -> tuple[bool, str, float]:
    """The free-memory check, again every VRAM_POLL_S up to wait_min minutes (a model another program loaded leaves
    the card when its keep_alive ends: nothing is unloaded for it). (ok, why, seconds waited)."""
    waited = 0.0
    ok, why = check()
    while not ok and waited < wait_min * 60:
        if not waited:
            log(f"waiting up to {wait_min:g} min for free GPU memory: {why}")
        sleep(VRAM_POLL_S)
        waited += VRAM_POLL_S
        ok, why = check()
    return ok, why, waited


def measure(args, log=print, *, free_mb=tabby.free_vram_mb, held_mb=ollama_model_mb, start=tabby.start,
            stop=tabby.stop, healthy=tabby.healthy, gguf=ask_ollama, exl3=ask_tabby, unload=unload_gguf,
            busy: Callable[[], str] | None = None, cool_down=cool, sleep=time.sleep) -> dict:
    """The A B B A run; every dependency is passed in (the tests use fakes). The report dict."""
    folder = run_folder(args.out)
    busy = busy or (lambda: busy_reason(folder))

    def pause() -> float:
        return wait_if_paused(busy, sleep=sleep, log=log)

    report: dict[str, Any] = {"gguf_model": GGUF_MODEL, "exl3_model": EXL3_MODEL, "context": CONTEXT,
                              "repeats": args.repeats, "max_tokens": args.max_tokens, "started":
                              time.strftime("%Y-%m-%dT%H:%M:%S"), "blocks": [], "quality": {}, "notes": []}
    pause()
    ok, why, waited = wait_vram(lambda: free_ok(free_mb(), held_mb()), args.vram_wait_min, sleep, log)
    report["vram_check"] = why + (f" (after {waited / 60:.0f} min of waiting)" if waited else "")
    if not ok:
        report.update(status="refused", reason=why)
        return report
    report["blocks"].append(speed_block("G1", gguf, args.repeats, 0, args.max_tokens, pause, cool_down, log))
    report["quality"]["gguf"] = quality_block(gguf, pause)
    unload()
    sleep(5)
    pause()
    ok, why, waited = wait_vram(lambda: free_ok(free_mb()), args.vram_wait_min, sleep, log)
    report["vram_check_exl3"] = why + (f" (after {waited / 60:.0f} min of waiting)" if waited else "")
    started_here = False
    if not ok:
        report["notes"].append(f"EXL3 not measured: {why}")
    else:
        already = healthy()
        try:
            code = 0 if already else start()
            started_here = not already
            if code != 0:
                report["notes"].append(f"TabbyAPI did not start (exit {code}): see {tabby.LOG}")
            else:
                if already:
                    report["notes"].append("TabbyAPI was already running: measured, not stopped here")
                report["blocks"].append(speed_block("E1", exl3, args.repeats, 12, args.max_tokens, pause,
                                                    cool_down, log))
                report["quality"]["exl3"] = quality_block(exl3, pause)
                report["blocks"].append(speed_block("E2", exl3, args.repeats, 24, args.max_tokens, pause,
                                                    cool_down, log))
        finally:
            if started_here:
                stop()
    report["blocks"].append(speed_block("G2", gguf, args.repeats, 36, args.max_tokens, pause, cool_down, log))
    unload()
    return finish(report)


def finish(report: dict) -> dict:
    blocks = {block["name"]: block for block in report["blocks"]}
    gguf = arm_summary([blocks[name] for name in ("G1", "G2") if name in blocks])
    exl3 = arm_summary([blocks[name] for name in ("E1", "E2") if name in blocks])
    speed, diff = speed_verdict(gguf, exl3)
    quality, counts = quality_verdict(report["quality"].get("gguf") or [], report["quality"].get("exl3") or [])
    for first, second in (("G1", "G2"), ("E1", "E2")):
        a = (blocks.get(first) or {}).get("summary", {}).get("decode_tps")
        b = (blocks.get(second) or {}).get("summary", {}).get("decode_tps")
        drift = pct(b, a)
        if drift is not None and abs(drift) > DRIFT_PCT:
            report["notes"].append(f"{first} -> {second}: decode {drift:+.1f}% (the card drifted: heat or clocks)")
    report.update(status="measured" if speed != "not_measured" else "not_measured", gguf=gguf, exl3=exl3,
                  speed=speed, speed_diff=diff, quality_verdict=quality, quality_counts=counts,
                  answer=answer(speed, quality))
    return report


def answer(speed: str, quality: str) -> str:
    if speed == "not_measured" or quality == "not_measured":
        return "not measured"
    if speed == "exl3_faster" and quality == "equal":
        return "yes: EXL3 on TabbyAPI is faster at equal answer quality"
    if speed == "exl3_faster":
        return "no: EXL3 is faster but answers worse"
    return "no: " + {"gguf_faster": "the GGUF path is faster", "same_speed": "the same speed"}[speed] + \
        (" and EXL3 answers worse" if quality == "worse" else "")


def text(report: dict) -> str:
    if report.get("status") == "refused":
        return f"RT-11 EXL3 vs GGUF: refused: {report.get('reason')}"
    lines = [f"RT-11: {report['exl3_model']} (TabbyAPI) against {report['gguf_model']} (Ollama, the GGUF path), "
             f"context {report['context']}, {report['repeats']} decode + {report['repeats']} prefill requests a block, "
             f"order G1 E1 E2 G2"]
    for block in report["blocks"]:
        found = block["summary"]
        lines.append(f"  {block['name']}: decode {found['decode_tps']} tok/s, prefill {found['prefill_tps']} tok/s, "
                     f"VRAM used {block.get('vram_mb')} MB, errors {found['errors']}, paused {block['paused_s']:.0f} s")
    diff = report.get("speed_diff") or {}
    counts = report.get("quality_counts") or {}
    lines += [f"GGUF: decode {report['gguf'].get('decode_tps')} tok/s, prefill {report['gguf'].get('prefill_tps')} "
              f"tok/s; EXL3: decode {report['exl3'].get('decode_tps')} tok/s, prefill "
              f"{report['exl3'].get('prefill_tps')} tok/s (decode {diff.get('decode_pct')}%, prefill "
              f"{diff.get('prefill_pct')}%): {report['speed']}",
              f"quality: GGUF {counts.get('gguf')}/{counts.get('of')}, EXL3 {counts.get('exl3')}/{counts.get('of')} "
              f"(tolerance {QUALITY_TOLERANCE}): {report['quality_verdict']}",
              f"answer: {report['answer']}"]
    lines += [f"note: {note}" for note in report.get("notes") or []]
    return "\n".join(lines)


def write(report: dict, out: Path, facts: Path | None) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{NAME}.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    (out / f"{NAME}.txt").write_text(text(report) + "\n", encoding="utf-8")
    if facts is not None:
        status = {"refused": "skipped", "measured": "passed"}.get(report.get("status"), "failed")
        numbers = {"speed": report.get("speed"), "quality": report.get("quality_verdict"),
                   "gguf": report.get("gguf"), "exl3": report.get("exl3"), "diff": report.get("speed_diff"),
                   "quality_counts": report.get("quality_counts")}
        facts.parent.mkdir(parents=True, exist_ok=True)
        facts.write_text(json.dumps({"status": status, "numbers": numbers,
                                     "text": text(report).splitlines()[-1] if status != "passed" else
                                     f"RT-11: {report.get('answer')}"}, indent=1, default=str), encoding="utf-8")


def plan_text(args) -> str:
    free = tabby.free_vram_mb()
    checks = tabby.check() if args.check else []
    lines = [f"RT-11 plan: {EXL3_MODEL} on TabbyAPI ({TABBY_URL}) against {GGUF_MODEL} in Ollama (the GGUF path), "
             f"context {CONTEXT}, order G1 E1 E2 G2: each block 1 warm-up + {args.repeats} decode (up to "
             f"{args.max_tokens} tokens) + {args.repeats} prefill (~5,000-token prompt) requests; the quality set "
             f"({len(QUALITY)} questions) on G1 and E1",
             f"refused below {NEEDED_FREE_MB} MB free on the GPU (now: {free if free is not None else 'unknown'} MB "
             f"free, + {ollama_model_mb()} MB the GGUF model holds in Ollama)",
             f"pre-registered: faster = decode median >= +{FASTER_PCT:g}% and prefill >= -{FASTER_PCT:g}%; equal "
             f"quality = EXL3 at most {QUALITY_TOLERANCE} fewer correct of {len(QUALITY)}",
             f"model folder: {tabby.MODELS / EXL3_MODEL} ({'present' if (tabby.MODELS / EXL3_MODEL).is_dir() else 'MISSING'})",
             f"TabbyAPI venv: {tabby.VENV_PYTHON} ({'present' if tabby.VENV_PYTHON.is_file() else 'MISSING'})",
             f"gpu lock: {args.gpu_lock or '(none: the trials runner holds its own)'}; pause: the run folder "
             f"{run_folder(args.out) or '(none: chats only)'}",
             f"out: {args.out}  facts: {args.facts}"]
    lines += [f"[{'ok' if ok else 'NO'}] {what}: {detail}" for what, ok, detail in checks]
    lines.append("Nothing ran: --run needs the owner's go (GPU).")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="the plan only (default)")
    parser.add_argument("--check", action="store_true", help="with --dry-run: tabbyapi_exl3.py --check (no GPU)")
    parser.add_argument("--run", action="store_true", help="GPU: the owner's go")
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "bench" / NAME / time.strftime("%Y%m%d-%H%M"))
    parser.add_argument("--facts", type=Path, default=None, help="the trials runner's facts file")
    parser.add_argument("--gpu-lock", default="", help="a shared GPU lock file (never the trials runner's own)")
    parser.add_argument("--repeats", type=int, default=REPEATS)
    parser.add_argument("--max-tokens", type=int, default=MAX_TOKENS)
    parser.add_argument("--vram-wait-min", type=float, default=VRAM_WAIT_MIN,
                        help="minutes to wait for 6,500 MB free before refusing (0 = refuse at once)")
    args = parser.parse_args(argv)
    if args.repeats < 1:
        parser.error("--repeats: at least 1")
    if not args.run or args.dry_run:
        print(plan_text(args))
        return 0
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))     # a stop still stops TabbyAPI (measure's finally)
    lock = take_lock(args.gpu_lock)
    try:
        report = measure(args)
    finally:
        if lock is not None:
            lock.close()
    write(report, args.out, args.facts)
    print(text(report))
    return 0 if report.get("status") in ("measured", "refused") else 1


if __name__ == "__main__":
    sys.exit(main())
