"""
The engine's own share of a turn's latency, offline (TODO_LIST L2.2): whole chat turns through the real ChatRunner
with a scripted model that answers at once (or after --model-delay-ms), on the suite's isolated settings with the
shipped switches (no real data, no Ollama, no GPU, no network), after the engine's background start-up.

  SCENARIOS  light: N light questions in one chat; tools: N turns where the model calls read_file in a project, then
             answers; long: N light questions in a chat of --long stored messages; mixed: a chat that changes subject
             every turn (12 subjects: weather, a file, a search, an image, a reminder, mail, a song, a voice...)
  RECORD     per turn: total; preparation (start to the first model request); the gaps between a reply's end and the
             next request; the tail (last reply to "done"); side model calls; the first request's tool list and
             system prompt against the chat's previous request (changed / the list started again: a tool the
             selector offered left it). Over the run: every event-loop stall >= --watch-ms with its stack
             (engine/core/perf/loop_lag.py), measured turns and each chat's first turn apart; the phase timings.
  TARGETS    preparation <= 10 % (against --reference-s, a light idle turn's model time), the list started again in
             <= 5 % of the turns, no stall >= 250 ms. Light-question p90 under load <= 3x idle needs a real model:
             bench/latency/whole_request_bench.py, live.

Timings are noisy on a busy machine: compare runs on the same machine, interleaved (an A/B of a switch: --setting).

    python bench/latency/engine_overhead.py [--light 20] [--tools 20] [--long 900] [--long-turns 10] [--mixed 24]
        [--repeats 3] [--setting performance.warm_turn_path=false] [--cprofile out.pstats] [--json out.json]
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import statistics
import sys
import tempfile
import time
import zlib
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MODEL = "m-overhead"
SCENARIOS = ("light", "tools", "long", "mixed")
STALL_MS = 250.0                 # the L2.2 target: no stall this long
WATCH_MS = 50.0                  # stalls from this length are recorded (with their stack) to find the causes
HEARTBEAT_S = 0.005
EMBED_SIZE = 1024                # bge-m3's size (memory.embedding_model): the turn's cosines cost what they cost live
WORD = re.compile(r"\w+")
REFERENCE_S = 2.0                # the model's own time of a light idle turn the preparation share is taken against
TARGETS = {"prep_share": 0.10, "tool_list_restarts": 0.05, "stall_ms": STALL_MS}
LIGHT = ("What is the capital of France?", "How many days are in a leap year?", "Translate 'good morning' to Italian.",
         "What is 12 times 7?", "Name a prime number above 50.", "Which planet is the largest?")
# Tools the agent loop itself adds or hides at the first request by the context budget (not the selector)
LOOP_TOOLS = frozenset({"recall_context"})
# (section, key) the suite's isolated settings change and the bench puts back as shipped (as_shipped)
# (gc_freeze off, every full collection walked the whole start-up: 100-140 ms "stalls" the shipped engine has not)
SHIPPED = (("agent", "domain_agents"), ("ollama", "latest_note_only"), ("ollama", "cold_drops_past_notes"),
           ("performance", "warm_turn_path"), ("performance", "gc_freeze"))
TOOL_ASK = "Read notes.txt and summarise it"
# A chat that changes subject at every turn (the tool list restarts of everyday use)
# (12 subjects: past them the chat's list holds more than base + performance.sticky_extra_tools and starts again)
MIXED = ("What is the capital of France?", "What's the weather in Rome tomorrow?", TOOL_ASK,
         "Write a short poem about the sea", "Search the web for the latest Python release",
         "Generate an image of a cat on a sofa", "What is 12 times 7?", "Remind me tomorrow at 9 to call the dentist",
         "Check my email inbox for new mail", "Make a short song with a calm melody",
         "Read this text aloud with a voice",
         "Unpack the zip archive I downloaded")
WORDS = ("the engine keeps every chat in order while the model writes an answer about files tests memory "
         "projects voices songs plans and the weather of tomorrow with a short list of steps").split()


# --------------------------------------------------------------------------- #
# Pure helpers (tested on fabricated values)
# --------------------------------------------------------------------------- #

def percentile(values: list[float], share: float) -> float:
    """The nearest-rank percentile (share 0.9 = p90) of `values`; 0.0 for none."""
    ordered = sorted(values)
    if not ordered:
        return 0.0
    rank = max(1, min(len(ordered), -int(-share * len(ordered) // 1)))
    return ordered[rank - 1]


def spread(values: list[float]) -> dict:
    """Median / p90 / max in ms, rounded to 0.1."""
    if not values:
        return {"median": 0.0, "p90": 0.0, "max": 0.0}
    return {"median": round(statistics.median(values), 1), "p90": round(percentile(values, 0.9), 1),
            "max": round(max(values), 1)}


def text_of(index: int, length: int) -> str:
    """A deterministic message text of about `length` characters (different for every index)."""
    words, size, at = [], 0, index
    while size < length:
        words.append(WORDS[at % len(WORDS)])
        size += len(words[-1]) + 1
        at = (at * 7 + 3) % 1_000_003
    return " ".join(words)


def bag_of_words(text: str, size: int = EMBED_SIZE) -> list[float]:
    """A deterministic stand-in for an embedding: hashed word counts (texts sharing words come out close)."""
    vector = [0.0] * size
    for word in WORD.findall(text.lower()):
        vector[zlib.crc32(word.encode("utf-8")) % size] += 1.0
    return vector


def tools_digest(tools: list | None) -> str:
    """The digest of a request's whole tool list (names, descriptions, schemas) in the order it was sent."""
    return hashlib.sha256(json.dumps(tools or [], sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]


def tool_change(before: list[str], after: list[str], same_digest: bool) -> str:
    """
    How a turn's tool list differs from the chat's previous request: "" (the same bytes), "added" (new tools only),
    "removed", "swapped" (both), "order" (the same set, another order), "definitions" (the same names in the same
    order, another text: a description or a schema that moved).
    """
    if same_digest:
        return ""
    old, new = set(before), set(after)
    if old == new:
        return "order" if before != after else "definitions"
    if old < new:
        return "added"
    return "removed" if new < old else "swapped"


def restarts(turns: list[dict]) -> dict:
    """
    The turns after a chat's first whose first request sent another tool list (or another system prompt) than the
    chat's previous request: {"turns": counted, "tools": n, "system": n, "tools_share": n / counted, "kinds": {...},
    "restarted": n, "restart_share": n / counted}. "restarted": the list started again (a tool the selector offered
    left it: its sticky list rebuilt past base + performance.sticky_extra_tools); a tool the loop itself adds or hides
    by the context budget (LOOP_TOOLS) does not count. The other changes add tools: the backend re-reads the prompt
    from the tool definitions on all the same ("tools", "tools_share").
    """
    counted = [turn for turn in turns if turn.get("previous_tools") is not None]
    kinds = Counter(turn.get("tool_change") or "" for turn in counted if turn["first_tools"] != turn["previous_tools"])
    tools = sum(turn["first_tools"] != turn["previous_tools"] for turn in counted)
    system = sum(turn["first_system"] != turn["previous_system"] for turn in counted)
    restarted = sum(bool(set(turn.get("tools_removed") or ()) - LOOP_TOOLS) for turn in counted)
    return {"turns": len(counted), "tools": tools, "system": system,
            "tools_share": round(tools / len(counted), 3) if counted else 0.0, "kinds": dict(kinds),
            "restarted": restarted, "restart_share": round(restarted / len(counted), 3) if counted else 0.0}


def summary(turns: list[dict], reference_s: float) -> dict:
    """One scenario's turns summarised: spreads in ms, the preparation share, restarts, side calls."""
    prep = [turn["prep_ms"] for turn in turns if turn.get("prep_ms") is not None]
    gaps = [gap for turn in turns for gap in turn.get("gaps_ms", [])]
    share = [p / (p + reference_s * 1000.0) for p in prep] if reference_s > 0 else []
    return {"turns": len(turns), "total_ms": spread([turn["total_ms"] for turn in turns]), "prep_ms": spread(prep),
            "gap_ms": spread(gaps), "tail_ms": spread([turn["tail_ms"] for turn in turns if "tail_ms" in turn]),
            "loop_lag_ms": spread([turn["loop_lag_ms"] for turn in turns]),
            "prep_share_p90": round(percentile(share, 0.9), 4) if share else None,
            "side_calls": round(statistics.mean([turn["side_calls"] for turn in turns]), 2) if turns else 0.0,
            "requests": round(statistics.mean([turn["requests"] for turn in turns]), 2) if turns else 0.0,
            "restarts": restarts(turns)}


def verdict(results: dict) -> dict:
    """Each offline-measurable target: met or not, from the scenarios' summaries and the stalls."""
    shares = [s["prep_share_p90"] for s in results["scenarios"].values() if s.get("prep_share_p90") is not None]
    counted = [s["restarts"] for s in results["scenarios"].values()]
    total = sum(r["turns"] for r in counted)
    share = sum(r["restarted"] for r in counted) / total if total else 0.0
    changed = sum(r["tools"] for r in counted) / total if total else 0.0
    worst = max([stall["lag_ms"] for stall in results["stalls"]] + [0.0])
    cold = max([stall["lag_ms"] for stall in results.get("cold_stalls", [])] + [0.0])
    return {"prep_share": {"value": max(shares) if shares else None, "target": TARGETS["prep_share"],
                           "met": bool(shares) and max(shares) <= TARGETS["prep_share"]},
            "tool_list_restarts": {"value": round(share, 3), "target": TARGETS["tool_list_restarts"],
                                   "met": share <= TARGETS["tool_list_restarts"], "any_change": round(changed, 3)},
            "stall_ms": {"value": worst, "target": TARGETS["stall_ms"], "met": worst < TARGETS["stall_ms"]},
            "first_turn_stall_ms": {"value": cold, "target": TARGETS["stall_ms"], "met": cold < TARGETS["stall_ms"]}}


# --------------------------------------------------------------------------- #
# The scripted model: records when each request starts and each reply ends
# --------------------------------------------------------------------------- #

def text(content: str) -> dict:
    return {"message": {"content": content}, "done": True, "done_reason": "stop", "prompt_eval_count": 100,
            "eval_count": 20}


def tool_call(name: str, arguments: dict) -> dict:
    return {"message": {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]},
            "done": True, "prompt_eval_count": 100, "eval_count": 10}


class TimedModel:
    """chat_stream / chat / embed of a fake backend. `plan`: the scripts of the coming requests (then "Done.")."""

    def __init__(self, delay_s: float = 0.0):
        self.delay_s = delay_s
        self.plan: list[list[dict]] = []
        self.requests: list[dict] = []
        self.side_calls = 0
        self.side_origins: list[str] = []          # the engine line of each side call (what a real model would answer)

    def chat_stream(self, model, messages, tools=None, think=None, options=None, **kwargs):
        record = {"at": time.perf_counter(), "ended": None, "tools": tools_digest(tools),
                  "names": [(t.get("function") or {}).get("name", "") for t in tools or []],
                  "system": hashlib.sha256(str(messages[0].get("content") if messages else "").encode())
                  .hexdigest()[:16],
                  "messages": len(messages)}
        self.requests.append(record)
        script = self.plan.pop(0) if self.plan else [text("Done.")]
        delay = self.delay_s

        async def stream():
            try:
                if delay:
                    await asyncio.sleep(delay)
                for chunk in script:
                    yield chunk
            finally:
                record["ended"] = time.perf_counter()
        return stream()

    async def chat(self, model, messages, *args, **kwargs):
        from engine.core.perf.loop_lag import origin

        self.side_calls += 1
        self.side_origins.append(origin(sys._getframe(1)))
        # the last line of the request: words its source holds (a summary is kept, not asked again every turn)
        lines = str(messages[-1].get("content") or "").strip().splitlines() if messages else []
        return {"content": lines[-1][:200] if lines else ""}

    async def embed(self, model, texts, *args, **kwargs):
        # a real embedding is an HTTP call: the loop waits, it never computes (here: in a thread, off the loop)
        return await asyncio.to_thread(lambda: [bag_of_words(text) for text in texts])


def offline_model(services, delay_s: float = 0.0) -> TimedModel:
    """The engine's model calls answered by a TimedModel; nothing else replaced (tool choice, memory, prompts run)."""
    from types import SimpleNamespace

    from engine.llm.catalogue.model_registry import ModelInfo

    info = ModelInfo(name=MODEL, capabilities=["tools"], context_length=16384, parameter_size="8.0B")
    model = TimedModel(delay_s)

    async def model_of(name):
        return info if name == MODEL else None

    async def installed(*args, **kwargs):
        return [info]

    async def num_ctx(*args, **kwargs):
        return {"num_ctx": 16384}

    async def where():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    async def allow(*args, **kwargs):
        return True

    services.models.get, services.models.list_models = model_of, installed
    services.memory_planner.options_for, services.location.current = num_ctx, where
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.ollama.chat_stream, services.ollama.chat = model.chat_stream, model.chat
    services.ollama.embed = model.embed
    services.permissions.request = allow
    return model


# --------------------------------------------------------------------------- #
# Turns
# --------------------------------------------------------------------------- #

class Heartbeat:
    """The longest the loop was held up (a HEARTBEAT_S sleep that woke late) since the last reset."""

    def __init__(self):
        self.max_s, self._task = 0.0, None

    async def _beat(self):
        while True:
            before = time.perf_counter()
            await asyncio.sleep(HEARTBEAT_S)
            self.max_s = max(self.max_s, time.perf_counter() - before - HEARTBEAT_S)

    def start(self):
        self._task = asyncio.get_running_loop().create_task(self._beat())

    async def stop(self):
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass


async def one_turn(runner, model: TimedModel, heartbeat: Heartbeat, chat_id: str, message: str,
                   scripts: list[list[dict]], previous: dict | None) -> dict:
    """A whole turn through ChatRunner.stream_turn, its timings read off the model's request records."""
    from engine.agents.chat.request import ChatTurnRequest

    model.plan = [list(script) for script in scripts]
    first, side = len(model.requests), model.side_calls
    heartbeat.max_s = 0.0
    started = time.perf_counter()
    async for _ in runner.stream_turn(ChatTurnRequest(conversation_id=chat_id, message=message, model=MODEL,
                                                      language="en", effort="fast")):
        pass
    ended = time.perf_counter()
    calls = model.requests[first:]
    turn = {"total_ms": (ended - started) * 1000, "requests": len(calls), "side_calls": model.side_calls - side,
            "loop_lag_ms": heartbeat.max_s * 1000, "prep_ms": None, "gaps_ms": []}
    if calls:
        turn["prep_ms"] = (calls[0]["at"] - started) * 1000
        turn["gaps_ms"] = [(later["at"] - earlier["ended"]) * 1000 for earlier, later in zip(calls, calls[1:])
                           if earlier["ended"] is not None]
        if calls[-1]["ended"] is not None:
            turn["tail_ms"] = (ended - calls[-1]["ended"]) * 1000
        turn["first_tools"], turn["first_system"] = calls[0]["tools"], calls[0]["system"]
        turn["names"] = calls[0]["names"]
        if previous is not None:
            turn["previous_tools"], turn["previous_system"] = previous["tools"], previous["system"]
            turn["tool_change"] = tool_change(previous["names"], calls[0]["names"],
                                              previous["tools"] == calls[0]["tools"])
            if turn["tool_change"]:
                turn["tools_added"] = [n for n in calls[0]["names"] if n not in previous["names"]]
                turn["tools_removed"] = [n for n in previous["names"] if n not in calls[0]["names"]]
    turn["last"] = calls[-1] if calls else previous
    return turn


def fill(services, chat_id: str, count: int) -> None:
    """`count` stored messages, user and assistant in turn, before the measured turns."""
    for index in range(count):
        role = "user" if index % 2 == 0 else "assistant"
        services.conversations.add_message(chat_id, role, text_of(index, 120 if role == "user" else 600),
                                           model=MODEL if role == "assistant" else None)


def make_chat(name: str, services, long_messages: int, workspace: Path) -> str:
    """A new chat of the scenario (filled before any timing: storing 900 messages is not a turn)."""
    chat_id = services.conversations.create_conversation(model=MODEL)["id"]
    if name == "long":
        fill(services, chat_id, long_messages)
    if name == "tools":
        services.conversations.update_conversation(chat_id, code_folder=str(workspace))
    return chat_id


def turn_script(name: str, index: int) -> tuple[str, list[list[dict]]]:
    """The message of the scenario's index-th turn and what the model answers to it."""
    read = [[tool_call("read_file", {"path": "notes.txt"})], [text("It says hello.")]]
    if name == "tools":
        return TOOL_ASK, read
    if name == "mixed":
        message = MIXED[index % len(MIXED)]
        return message, read if message == TOOL_ASK else [[text(text_of(index, 400))]]
    return LIGHT[index % len(LIGHT)], [[text(text_of(index, 400))]]


async def scenario(name: str, chat_id: str, runner, model: TimedModel, heartbeat: Heartbeat, turns: int,
                   windows: list, profiler=None) -> tuple[dict, list[dict]]:
    """
    One chat of the scenario: (its warm-up turn, the `turns` measured turns). The warm-up turn is the chat's first
    (the first of the process loads what no start-up step loaded): reported apart, `windows` marks it cold.
    profiler: a cProfile.Profile enabled around the measured turns only.
    """
    done, previous = [], None
    for index in range(turns + 1):
        message, scripts = turn_script(name, index)
        started = time.time()
        if profiler is not None and index:
            profiler.enable()
        turn = await one_turn(runner, model, heartbeat, chat_id, message, scripts, previous)
        if profiler is not None and index:
            profiler.disable()
        windows.append((started, time.time(), index == 0))
        previous = turn.pop("last")
        done.append(turn)
    return done[0], done[1:]


def split_stalls(stalls: list[dict], windows: list[tuple[float, float, bool]]) -> tuple[list[dict], list[dict]]:
    """(warm, cold): the stalls detected inside a measured turn and inside a chat's warm-up turn; others dropped."""
    warm, cold = [], []
    for stall in stalls:
        inside = [window for window in windows if window[0] <= stall["at"] <= window[1]]
        if inside:
            (cold if inside[0][2] else warm).append(stall)
    return warm, cold


# --------------------------------------------------------------------------- #
# The run (in this process, on isolated settings)
# --------------------------------------------------------------------------- #

def as_shipped(config: Path) -> None:
    """
    The switches the suite turns away from the shipped defaults for its own checks (the domain agents on, every turn's
    notes kept) set back to the versioned settings: the bench measures the engine as it ships.
    """
    import yaml

    versioned = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8")) or {}
    data = yaml.safe_load(config.read_text(encoding="utf-8")) or {}
    for section, key in SHIPPED:
        if key in (versioned.get(section) or {}):
            data.setdefault(section, {})[key] = versioned[section][key]
    config.write_text(yaml.safe_dump(data), encoding="utf-8")


def apply_settings(settings, assignments: list[str]) -> None:
    """SECTION.KEY=VALUE pairs set on the settings (the value read as YAML: false, 3, 0.5, text)."""
    import yaml

    for assignment in assignments:
        path, _, value = assignment.partition("=")
        section, _, key = path.partition(".")
        setattr(getattr(settings, section), key, yaml.safe_load(value))


def isolated_services(folder: Path):
    """The test suite's isolated settings (no real data, no local overlay, the network guard) and the services."""
    from tests.support import network_guard

    network_guard.install()
    import tests.conftest as setup                   # the suite's isolated settings (no real data)

    folder.mkdir(parents=True, exist_ok=True)
    config = setup.write_isolated_config(folder)
    as_shipped(config)
    os.environ["CARLEGID_CONFIG"] = str(config)
    os.environ["CARLEGID_LOCAL_CONFIG"] = str(folder / "no-local-overlay.yaml")
    from engine.core import settings as settings_module

    settings_module.get_settings.cache_clear()
    settings = settings_module.get_settings()
    settings.ensure_directories()
    from engine.app.container import build_services

    services = build_services(settings)
    from engine.app.main import create_app

    create_app()                                     # the routes' modules imported, as in the running engine

    async def nothing_loaded(*args, **kwargs):
        return []

    services.ollama.loaded_models = services.ollama.list_running = nothing_loaded
    return services


async def measure(services, args, workspace: Path) -> dict:
    from engine.agents.chat.runner import ChatRunner
    from engine.core.perf import PHASES, LoopLagMonitor

    apply_settings(services.settings, args.setting)
    model = offline_model(services, args.model_delay_ms / 1000.0)
    runner = ChatRunner(services)
    counts = {"light": args.light, "tools": args.tools, "long": args.long_turns, "mixed": args.mixed}
    chats = {(repeat, name): make_chat(name, services, args.long, workspace)
             for repeat in range(args.repeats) for name in args.scenarios}
    windows: list[tuple[float, float, bool]] = []
    monitor = LoopLagMonitor(args.watch_ms, keep=10_000)
    monitor.start()
    heartbeat = Heartbeat()
    heartbeat.start()
    per: dict[str, list[dict]] = {name: [] for name in args.scenarios}
    first: dict[str, list[dict]] = {name: [] for name in args.scenarios}       # each chat's warm-up turn
    repeats: dict[str, list[dict]] = {name: [] for name in args.scenarios}
    profiler = None
    if args.cprofile:
        import cProfile

        profiler = cProfile.Profile()
    if args.startup:
        from engine.app.warm_up import background_startup

        await background_startup(services)           # what the engine prepares at start-up, before any chat
    PHASES.reset()
    try:
        for repeat in range(args.repeats):
            for name in args.scenarios:
                warm_up, turns = await scenario(name, chats[repeat, name], runner, model, heartbeat, counts[name],
                                                windows, profiler)
                first[name].append(warm_up)
                per[name] += turns
                repeats[name].append(summary(turns, args.reference_s))
                print(f"repeat {repeat + 1} {name}: total p90 {repeats[name][-1]['total_ms']['p90']} ms",
                      file=sys.stderr, flush=True)
    finally:
        await heartbeat.stop()
        await monitor.stop()
        if profiler is not None:
            profiler.dump_stats(args.cprofile)
    warm, cold = split_stalls(monitor.stats()["last"], windows)
    results = {"watch_ms": args.watch_ms, "model_delay_ms": args.model_delay_ms, "reference_s": args.reference_s,
               "repeats": args.repeats,
               "scenarios": {name: summary(turns, args.reference_s) for name, turns in per.items()},
               "per_repeat": repeats,
               "first_turns": {name: {"total_ms": [round(t["total_ms"], 1) for t in turns],
                                      "prep_ms": [round(t["prep_ms"] or 0.0, 1) for t in turns]}
                               for name, turns in first.items()},
               "tool_lists": sorted({" ".join(t.get("names", [])) for ts in per.values()
                                                            for t in ts}),
               "stalls": sorted(warm, key=lambda stall: -stall["lag_ms"]),
               "cold_stalls": sorted(cold, key=lambda stall: -stall["lag_ms"]),
               "side_origins": dict(Counter(model.side_origins).most_common()), "phases": PHASES.summary(),
               "tool_changes": [{"scenario": name, "kind": t["tool_change"], "added": t.get("tools_added", []),
                                 "removed": t.get("tools_removed", [])}
                                for name, ts in per.items() for t in ts if t.get("tool_change")]}
    results["targets"] = verdict(results)
    return results


def where(stall: dict) -> str:
    """The stall's blocking line: the monitor's "origin" (CarlEgid's own line) or else the innermost engine frame."""
    lines = [line.strip() for line in stall.get("stack", "").splitlines()]
    found = [line[len("origin: "):] for line in lines if line.startswith("origin: ")]
    if found:
        return found[-1]
    frames = [line for line in lines if line.startswith('File "') and "/engine/" in line]
    return frames[-1].split("/engine/", 1)[1].replace('", line ', ":") if frames else "(no engine frame)"


def report(results: dict) -> str:
    lines = [f"model delay {results['model_delay_ms']} ms, reference {results['reference_s']} s, "
             f"{results['repeats']} repeats",
             "scenario  turns  total med/p90/max ms     prep med/p90 ms   gap med/p90 ms   tail med ms  lag max ms"
             "  side  restarted/changed/system  first turns total ms"]
    for name, s in results["scenarios"].items():
        r, first = s["restarts"], results.get("first_turns", {}).get(name, {}).get("total_ms", [])
        lines.append(f"{name:8s} {s['turns']:6d}  {s['total_ms']['median']:7.1f} {s['total_ms']['p90']:7.1f} "
                     f"{s['total_ms']['max']:7.1f}  {s['prep_ms']['median']:7.1f} {s['prep_ms']['p90']:7.1f}  "
                     f"{s['gap_ms']['median']:7.1f} {s['gap_ms']['p90']:7.1f}  {s['tail_ms']['median']:10.1f}  "
                     f"{s['loop_lag_ms']['max']:9.1f}  {s['side_calls']:4.1f}  "
                     f"{r['restarted']}/{r['tools']}/{r['system']} of {r['turns']}  {first}")
    lines.append("")
    for key, target in results["targets"].items():
        lines.append(f"target {key:20s} value {target['value']}  target {target['target']}  "
                     f"{'MET' if target['met'] else 'NOT MET'}")
    for key, label in (("stalls", "measured turns"), ("cold_stalls", "warm-up turns (a chat's first, imports)")):
        lines.append(f"stalls >= {results['watch_ms']:.0f} ms in {label}: {len(results[key])}")
        for stall in results[key][:6]:
            lines.append(f"  {stall['lag_ms']} ms  {where(stall)}")
    if results["side_origins"]:
        lines.append("side model calls: " + ", ".join(f"{n} x {line}" for line, n in results["side_origins"].items()))
    return "\n".join(lines)


def arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--scenarios", nargs="+", choices=SCENARIOS, default=list(SCENARIOS))
    parser.add_argument("--light", type=int, default=20)
    parser.add_argument("--tools", type=int, default=20)
    parser.add_argument("--long", type=int, default=900, help="stored messages of the long chat")
    parser.add_argument("--long-turns", type=int, default=10)
    parser.add_argument("--mixed", type=int, default=24, help="turns of the chat that changes subject")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--model-delay-ms", type=float, default=0.0)
    parser.add_argument("--reference-s", type=float, default=REFERENCE_S)
    parser.add_argument("--cprofile", default="", help="the measured turns' cProfile stats (warm-up turns left out)")
    parser.add_argument("--setting", action="append", default=[], metavar="SECTION.KEY=VALUE",
                        help="a setting changed for the run (an A/B), e.g. performance.warm_turn_path=false")
    parser.add_argument("--watch-ms", type=float, default=WATCH_MS, help="record the stalls from this length")
    parser.add_argument("--no-startup", dest="startup", action="store_false",
                        help="skip the engine's background start-up (the tests of the harness)")
    parser.add_argument("--json", default="")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = arguments(argv)
    with tempfile.TemporaryDirectory(prefix="carlegid_overhead_") as folder:
        services = isolated_services(Path(folder) / "engine")
        workspace = Path(folder) / "project"
        workspace.mkdir()
        (workspace / "notes.txt").write_text("hello\n", encoding="utf-8")
        results = asyncio.run(measure(services, args, workspace))
        services.database.close()
    print(report(results))
    if args.json:
        Path(args.json).write_text(json.dumps(results, indent=1) + "\n", encoding="utf-8")
    sys.stdout.flush()
    os._exit(0)                # the engine's daemon threads and executors are not waited for: the numbers are out


if __name__ == "__main__":
    sys.exit(main())
