"""
ollama.context_shared_card on the real card, in about 6 minutes (engine/llm/residency/shared_card.py): the planner of
CarlEgid and the real Ollama, no staging copy, no chat, nothing of data/ read or written.

    python scripts/bench/shared_card_check.py --run --out DIR [--facts F] [--model qwen3.5:9b]    GPU: the owner's go
    python scripts/bench/shared_card_check.py                                                     the plan, no GPU

One arm (order OFF ON ON OFF, each with an empty calibration file):
  free     the model is not loaded, the card is free: a turn loads it (whole, on this machine)
  taken    it is unloaded and a small process of this script holds --hold-mb of the GPU: two turns, the second grows
  again    the process ends: a turn, its speed, then two more turns

Rule, fixed before the run: ON passes when, with the card free again, the model is whole on the GPU in every ON arm,
its median speed there is at least 1.15 x OFF's, and the last two turns load nothing; OFF already whole there = nothing
to gain, keep off. No setting is ever changed.

Refused when another program uses the card (--need-free-mb free, no other model in Ollama) or a chat runs on the live
CarlEgid; checked again before every step: another program that arrives stops the run, and nothing is concluded.
Everything it loads is unloaded and its own process ended at the end, also after an error or the runner's stop at its
cap; the rounds finished before a stop are kept in the report, without a verdict. Exit 0 = measured.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_chat_guard import stop_on_sigterm  # noqa: E402

OLLAMA = "http://127.0.0.1:11434"
LIVE_ACTIVE = "http://127.0.0.1:8780/api/chat-active/all"
ORDER = ("off", "on", "on", "off")
NEEDS = {"free": (18000, 18000), "taken": (18000, 27000), "again": (20000,), "after": (20000, 27000)}
GAIN = 1.15
TOKENS = 96
FEW_TOKENS = 12             # where only the share on the GPU and the reloads count: a split model writes 3-6 tokens/s
PROMPT = "Write a Python function that merges two sorted lists, then explain it line by line."
# Holds GPU memory through the CUDA driver alone (no framework): prints "held", then waits for its stdin to close
HOLDER = """
import ctypes, sys
cuda = ctypes.CDLL("libcuda.so.1")
def call(name, *args):
    code = getattr(cuda, name)(*args)
    if code: sys.exit(f"{name}: CUDA error {code}")
device, context, address = ctypes.c_int(), ctypes.c_void_p(), ctypes.c_ulonglong()
call("cuInit", 0); call("cuDeviceGet", ctypes.byref(device), 0)
call("cuCtxCreate_v2", ctypes.byref(context), 0, device)
call("cuMemAlloc_v2", ctypes.byref(address), ctypes.c_size_t(int(sys.argv[1]) << 20))
print("held", flush=True); sys.stdin.read()
"""


class Busy(RuntimeError):
    """Another program uses the card, or the owner chats: nothing is measured."""


def http(url: str, body: dict | None = None, timeout: float = 300) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as reply:                      # loopback only
        return json.loads(reply.read())


def loaded() -> list[dict]:
    return http(f"{OLLAMA}/api/ps", timeout=10).get("models") or []


def free_mb() -> int:
    found = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=20, check=True).stdout
    return int(found.split()[0])


def chats() -> int:
    try:
        return len(http(LIVE_ACTIVE, timeout=5).get("conversation_ids") or [])
    except OSError:
        return 0                                             # the live CarlEgid is not running


def decide(rows: list[dict]) -> tuple[str, str]:
    """(adopt | keep_off, why) by the rule fixed in the module's text."""
    on, off = ([row for row in rows if row["arm"] == arm] for arm in ("on", "off"))
    if not on or not off:
        return "not_measured", "an arm is missing"
    speed_on, speed_off = (statistics.median(row["tps"] for row in arm) for arm in (on, off))
    said = f"card free again: {speed_on:.1f} tokens/s on, {speed_off:.1f} off"
    if all(row["share"] >= 0.99 for row in off):
        return "keep_off", f"the model was whole again without it too ({said})"
    if any(row["share"] < 0.99 for row in on):
        return "keep_off", f"the model was still split with it ({said})"
    if any(row["later_loads"] for row in on):
        return "keep_off", f"the turns after it loaded the model again ({said})"
    if speed_on < GAIN * speed_off:
        return "keep_off", f"less than {GAIN} x faster ({said})"
    return "adopt", said


class Check:
    def __init__(self, args, log=print):
        self.args, self.log, self.holder = args, log, None
        self.rows: list[dict] = []                           # the finished rounds, kept if the run is stopped

    def guard(self, holding: bool = False, first: bool = False) -> None:
        """first: nothing at all may be loaded, the model of the check included (it would be somebody else's)."""
        others = [m["name"] for m in loaded() if first or m["name"] != self.args.model]
        own = sum(int(m.get("size_vram") or 0) >> 20 for m in loaded() if m["name"] == self.args.model)
        free = free_mb() + own + (self.args.hold_mb if holding else 0)
        if chats():
            raise Busy("a chat is running on CarlEgid")
        if others:
            raise Busy(f"another model is in Ollama: {', '.join(others)}")
        if free < self.args.need_free_mb - (1200 if own or holding else 0):          # the buffers beside a model
            raise Busy(f"{free} MB free on the GPU, {self.args.need_free_mb} needed")

    def unload(self) -> None:
        http(f"{OLLAMA}/api/generate", {"model": self.args.model, "keep_alive": 0})
        for _ in range(40):
            if not any(m["name"] == self.args.model for m in loaded()):
                time.sleep(1)                                # the driver gives the memory back a moment later
                return
            time.sleep(0.25)
        raise RuntimeError("the model did not leave the card")

    def hold(self) -> None:
        self.holder = subprocess.Popen([sys.executable, "-c", HOLDER, str(self.args.hold_mb)], stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE, text=True)
        if self.holder.stdout.readline().strip() != "held":
            raise RuntimeError("the GPU memory could not be held")

    def release(self) -> None:
        if self.holder is not None:
            self.holder.stdin.close()
            self.holder.wait(timeout=20)
            self.holder = None

    def ask(self, num_ctx: int, tokens: int = TOKENS) -> dict:
        reply = http(f"{OLLAMA}/api/generate", {
            "model": self.args.model, "prompt": PROMPT, "stream": False, "think": False, "keep_alive": "3m",
            "options": {"num_ctx": num_ctx, "num_predict": tokens, "temperature": 0, "seed": 7}})
        entry = next(m for m in loaded() if m["name"] == self.args.model)
        return {"num_ctx": num_ctx, "loaded_ctx": entry.get("context_length"),
                "share": round(entry["size_vram"] / entry["size"], 3),
                "tps": round(reply["eval_count"] / (reply["eval_duration"] / 1e9), 1),
                "load_s": round(reply.get("load_duration", 0) / 1e9, 1)}

    async def turn(self, planner, model, needs: tuple[int, ...], tokens: int = FEW_TOKENS) -> list[dict]:
        self.client.forget_loaded()
        planner.turn_opened()                                # the engine's order: opened, then measured
        try:
            await planner.begin_turn(model)
            steps = []
            for need in needs:
                planner.memory_freed()                       # no cached figure between two steps of a fast script
                self.client.forget_loaded()
                options = await planner.options_for(model, 16384, min_ctx=need)
                steps.append(self.ask(options["num_ctx"], tokens))
                planner.memory_freed()
            return steps
        finally:
            planner.turn_closed()

    async def arm(self, arm: str, client, model, folder: Path) -> dict:
        from engine.llm.residency.memory_planner import ContextPolicy, MemoryPlanner

        planner = MemoryPlanner(client, 16384, policy=ContextPolicy(shared_card=arm == "on"),
                                overrides_file=folder / "context.json")
        self.unload()
        self.guard()
        phases = {"free": await self.turn(planner, model, NEEDS["free"])}
        if not planner._whole_loads(model):                  # what the ON arm starts from: without it nothing is judged
            raise Busy("the planner did not measure the whole load on the free card")
        self.unload()
        self.hold()
        self.guard(holding=True)
        phases["taken"] = await self.turn(planner, model, NEEDS["taken"])
        phases["taken"] += await self.turn(planner, model, NEEDS["again"])       # measured split while it is taken
        self.release()
        time.sleep(1)
        self.guard()
        phases["again"] = await self.turn(planner, model, NEEDS["again"], TOKENS)     # the speed that is judged
        phases["after"] = [step for need in NEEDS["after"] for step in await self.turn(planner, model, (need,))]
        self.guard()
        last, contexts = phases["again"][-1], [step["loaded_ctx"] for step in phases["after"]]
        row = {"arm": arm, "share": last["share"], "tps": last["tps"], "context": last["loaded_ctx"],
               "later_loads": sum(1 for a, b in zip([last["loaded_ctx"], *contexts], contexts) if a != b),
               "phases": phases}
        self.log(f"{arm:3} free {phases['free'][-1]}\n    taken {phases['taken'][-1]}\n    again {last}, "
                 f"loads after it: {row['later_loads']}")
        return row

    async def run(self) -> list[dict]:
        from engine.llm.backends.ollama_client import OllamaClient
        from engine.llm.catalogue.model_registry import ModelInfo

        client = self.client = OllamaClient(OLLAMA)
        found = next(m for m in http(f"{OLLAMA}/api/tags")["models"] if m["name"] == self.args.model)
        info = http(f"{OLLAMA}/api/show", {"model": self.args.model})["model_info"]
        native = next(int(v) for k, v in info.items() if k.endswith(".context_length"))
        details = found["details"]
        model = ModelInfo(name=found["name"], context_length=native, size_bytes=found["size"],
                          parameter_size=details.get("parameter_size"), family=details.get("family"),
                          quantization=details.get("quantization_level"))
        with tempfile.TemporaryDirectory(prefix="carlegid_shared_card_") as folder:
            for index, arm in enumerate(ORDER):
                place = Path(folder) / f"{index}-{arm}"
                place.mkdir()
                self.rows.append(await self.arm(arm, client, model, place))
        return self.rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").strip().split("\n\n")[0])
    parser.add_argument("--run", action="store_true", help="measure (uses the GPU)")
    parser.add_argument("--model", default="qwen3.5:9b")
    parser.add_argument("--hold-mb", type=int, default=3000, help="GPU memory held in the taken phase")
    parser.add_argument("--need-free-mb", type=int, default=7300)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--facts", type=Path, default=None, help="the trials runner's facts file")
    args = parser.parse_args(argv)
    if not args.run:
        print((__doc__ or "").strip())
        return 0
    logging.basicConfig(level=logging.INFO, format="    | %(message)s", stream=sys.stdout)    # the planner's own words
    logging.getLogger("httpx").setLevel(logging.WARNING)
    stop_on_sigterm()                                        # a stop at the cap still unloads the model
    check, started = Check(args), time.time()
    try:
        check.guard(first=True)                              # before anything is touched
        try:
            verdict, why = decide(asyncio.run(check.run()))
        finally:
            check.release()
            check.unload()
    except Busy as busy:
        verdict, why = "not_measured", str(busy)
    except KeyboardInterrupt:
        verdict, why = "not_measured", f"stopped after {len(check.rows)} of {len(ORDER)} rounds"
    rows = check.rows
    report = {"verdict": verdict, "why": why, "seconds": round(time.time() - started), "rows": rows}
    print(f"{verdict}: {why} ({report['seconds']} s)")
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "shared-card.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    if args.facts:
        args.facts.parent.mkdir(parents=True, exist_ok=True)
        args.facts.write_text(json.dumps({"status": "not_measured" if verdict == "not_measured" else "passed",
                                          "numbers": {row["arm"] + str(i): {k: row[k] for k in ("share", "tps", "context")}
                                                      for i, row in enumerate(rows)},
                                          "text": f"{verdict}: {why}"}), encoding="utf-8")
    return 0 if verdict != "not_measured" else 3


if __name__ == "__main__":
    raise SystemExit(main())
