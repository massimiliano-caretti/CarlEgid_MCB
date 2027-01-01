"""
Start-up budget and per-turn engine overhead per profile (T57 / T58, I217 M0-M3): each profile (full, coding,
minimal, custom) in a fresh process, offline (the test suite's isolated settings, a scripted model that answers at
once, the network guard, no local overlay): no real data, no model, no network.

  start      seconds of settings + build_services + create_app, engine modules and RSS after it
  first      seconds from the process start to the first answered HTTP request (the real lifespan, GET /api/config)
  features   GET /api/features against what runs: the routes mounted, the tools registered, the system jobs and the
             features the interface is sent (GET /api/config); every mismatch is listed under "mismatches"
  turns      per chat length (10 / 100 / 400 / 1000 stored messages): the engine's ms per turn (the model answers
             at once, so the whole turn is the engine) median / p90 / max, the event-loop lag (the longest a 5 ms
             heartbeat was held up during the turns), SQLite commits per turn

    python scripts/dev/profile_budget.py [--profiles full minimal] [--sizes 10 100 400 1000] [--turns 7]
                                         [--json out.json]

Timings are noisy on a busy machine: compare runs of the same settings on the same machine, before and after a
change. Counts (modules, commits, routes, tools) are exact.
"""

from __future__ import annotations

import time

STARTED = time.perf_counter()                      # before any import: the first-request time counts the imports

import argparse  # noqa: E402
import asyncio  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import statistics  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
PROFILES = {"full": {}, "coding": {}, "minimal": {}, "custom": {"custom": ["memory", "voice"]}}
SIZES = (10, 100, 400, 1000)
TURNS = 7
HEARTBEAT_S = 0.005
WORDS = ("the engine keeps every chat in order while the model writes an answer about files tests memory "
         "projects voices songs plans and the weather of tomorrow with a short list of steps").split()


# --------------------------------------------------------------------------- #
# Pure helpers (tested on fabricated values)
# --------------------------------------------------------------------------- #

def percentile(values: list[float], share: float) -> float:
    """The nearest-rank percentile (share 0.9 = p90) of `values`."""
    ordered = sorted(values)
    if not ordered:
        return 0.0
    rank = max(1, min(len(ordered), int(-(-share * len(ordered) // 1))))
    return ordered[rank - 1]


def spread(values: list[float]) -> dict:
    """Median / p90 / max, rounded to 0.1."""
    return {"median": round(statistics.median(values), 1), "p90": round(percentile(values, 0.9), 1),
            "max": round(max(values), 1)} if values else {"median": 0.0, "p90": 0.0, "max": 0.0}


def text_of(index: int, length: int) -> str:
    """A deterministic message text of about `length` characters (different for every index)."""
    words, size, at = [], 0, index
    while size < length:
        words.append(WORDS[at % len(WORDS)])
        size += len(words[-1]) + 1
        at = (at * 7 + 3) % 1_000_003
    return " ".join(words)


def mismatches(active: set[str], routers: list[tuple[str, str]], mounted: set[str], tools: set[str],
               tools_by_feature: dict[str, set[str]], config_features: list[str]) -> list[str]:
    """
    What GET /api/features says runs against what does: every router of an active feature mounted and none of an
    inactive one (`routers`: (feature, "module:attribute"), `mounted`: the specs included in the app), no tool of an
    inactive feature (`tools`: "module:Class" registered), the features the interface is sent.
    """
    found = []
    missing = sorted(spec for feature, spec in routers if feature in active and spec not in mounted)
    extra = sorted(spec for feature, spec in routers if feature not in active and spec in mounted)
    if missing:
        found.append(f"routers of active features not mounted: {missing[:5]}")
    if extra:
        found.append(f"routers of inactive features mounted: {extra[:5]}")
    for feature, names in sorted(tools_by_feature.items()):
        present = names & tools
        if feature not in active and present:
            found.append(f"tools of the inactive feature {feature}: {sorted(present)[:5]}")
    if sorted(config_features) != sorted(active):
        found.append(f"/api/config features {sorted(config_features)} != active {sorted(active)}")
    return found


# --------------------------------------------------------------------------- #
# The child: one profile in this process
# --------------------------------------------------------------------------- #

def _rss_mb() -> float:
    try:
        with open("/proc/self/status", encoding="utf-8") as status:
            for line in status:
                if line.startswith("VmRSS:"):
                    return round(int(line.split()[1]) / 1024, 1)
    except OSError:
        pass
    import resource

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(peak / (1024 * 1024 if sys.platform == "darwin" else 1024), 1)


def _settings(folder: Path, profile: str):
    sys.path.insert(0, str(ROOT))
    from tests.support import network_guard

    network_guard.install()
    import tests.conftest as setup                   # the suite's isolated settings (no real data)

    folder.mkdir(parents=True, exist_ok=True)
    config = setup.write_isolated_config(folder)
    extra = PROFILES.get(profile, {})
    lines = [f"\nfeatures:\n  profile: {profile}"] + ([f"  custom: {json.dumps(extra['custom'])}"] if extra else [])
    config.write_text(config.read_text(encoding="utf-8") + "\n".join(lines) + "\n", encoding="utf-8")
    os.environ["CARLEGID_CONFIG"] = str(config)
    os.environ["CARLEGID_LOCAL_CONFIG"] = str(folder / "no-local-overlay.yaml")   # the code, never this machine
    from engine.core import settings as settings_module

    settings_module.get_settings.cache_clear()
    settings = settings_module.get_settings()
    settings.ensure_directories()
    # Kokoro's probe spawns `import kokoro` in the voice environment when one exists here (12-50 s on a busy machine
    # at the first page load): the engine is measured, not this machine's voice install
    settings.speech.voice_python = str(folder / "no-voice-python")
    return settings


def _features_check(app, services, settings, client) -> dict:
    """GET /api/features and /api/config against the mounted routes, the registered tools and the jobs."""
    from engine.app import features
    from engine.tools.framework import catalogue

    listed = client.get("/api/features").json()
    active = {f["name"] for f in listed["features"] if f["active"]}
    included_ids = {id(getattr(route, "original_router", route)) for route in app.router.routes}  # FastAPI wraps them
    included_paths = {getattr(route, "path", "") for route in app.router.routes}
    mounted = set()
    for _, spec in features.ROUTERS:
        module, attribute = spec.split(":")
        if module not in sys.modules:                       # never imported: not mounted (and not loaded now either)
            continue
        router = getattr(sys.modules[module], attribute)
        paths = {getattr(route, "path", "") for route in router.routes}
        if id(router) in included_ids or paths and paths <= included_paths:
            mounted.add(spec)
    by_feature: dict[str, set[str]] = {}
    for feature, spec in catalogue.TOOLS:
        by_feature.setdefault(feature, set()).add(spec)
    registered = {f"{type(t).__module__}:{type(t).__name__}" for t in services.tools.all()}
    config = client.get("/api/config").json().get("features", [])
    jobs = [job["name"] for job in client.get("/api/jobs/system").json()]
    return {"active": sorted(active), "problems": listed["problems"], "routers": len(mounted),
            "tools": len(services.tools.all()), "jobs": len(jobs),
            "mismatches": mismatches(active, list(features.ROUTERS), mounted, registered, by_feature, config)}


def _mock_model(services, answers: int):
    """The model answers at once (tests/support/reliability_chat.py), every side call is empty."""
    from types import SimpleNamespace

    from engine.llm.catalogue.model_registry import ModelInfo
    from tests.support.reliability_chat import MODEL, ScriptedModel, final_chunk

    async def model_of(name):
        return ModelInfo(name=MODEL, capabilities=["tools"], context_length=8192) if name == MODEL else None

    async def nothing(*args, **kwargs):
        return []

    async def num_ctx(*args, **kwargs):
        return {"num_ctx": 8192}

    async def where():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    async def side(*args, **kwargs):
        return {"content": ""}

    services.models.get, services.models.list_models = model_of, nothing
    services.memory_planner.options_for, services.location.current = num_ctx, where
    services.title_generator.generate, services.ollama.chat, services.ollama.embed = title, side, nothing
    services.settings.memory.auto_extract = False
    services.ollama.chat_stream = ScriptedModel([[final_chunk(text_of(1000 + i, 1500))] for i in range(answers)])
    return MODEL


def _turns(services, sizes: list[int], turns: int) -> dict:
    """Per chat length: engine ms per turn, the event-loop lag and the SQLite commits per turn."""
    from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
    from tests.support.reliability_chat import drain

    model = _mock_model(services, len(sizes) * (turns + 1))
    runner = ChatRunner(services)
    commits = [0]

    def traced(statement: str) -> None:
        if statement.lstrip()[:6].upper() == "COMMIT":
            commits[0] += 1

    services.database._connection.set_trace_callback(traced)
    out: dict = {}

    async def measure(size: int) -> dict:
        chat = services.conversations.create_conversation(model=model)
        filling = time.perf_counter()
        for index in range(size):
            role = "user" if index % 2 == 0 else "assistant"
            services.conversations.add_message(chat["id"], role, text_of(index, 120 if role == "user" else 600),
                                               model=model if role == "assistant" else None)
        print(f"{size} messages stored in {time.perf_counter() - filling:.1f} s", file=sys.stderr, flush=True)
        lag, beating = [0.0], [True]

        async def heartbeat():
            while beating[0]:
                before = time.perf_counter()
                await asyncio.sleep(HEARTBEAT_S)
                lag[0] = max(lag[0], time.perf_counter() - before - HEARTBEAT_S)

        beat = asyncio.create_task(heartbeat())
        spent, counted = [], []
        for turn in range(turns + 1):                       # the first turn of each chat warms caches: not counted
            commits[0] = 0
            lag[0] = 0.0 if turn == 1 else lag[0]
            started = time.perf_counter()
            await drain(runner.stream_turn(ChatTurnRequest(conversation_id=chat["id"], message=text_of(turn, 120),
                                                           model=model)))
            if turn:
                spent.append((time.perf_counter() - started) * 1000)
                counted.append(commits[0])
        beating[0] = False
        await beat
        return {"ms": spent and spread(spent), "loop_lag_ms": round(lag[0] * 1000, 1),
                "commits_per_turn": round(statistics.median(counted), 1) if counted else 0,
                "commits_max": max(counted) if counted else 0}

    async def every():
        for size in sizes:
            out[str(size)] = await measure(size)

    asyncio.run(every())
    services.database._connection.set_trace_callback(None)
    return out


def _mark(label: str) -> None:
    print(f"[{time.perf_counter() - STARTED:7.1f} s] {label}", file=sys.stderr, flush=True)


def child(folder: Path, profile: str, sizes: list[int], turns: int) -> dict:
    settings = _settings(folder, profile)
    from engine.app.container import build_services
    from engine.main import create_app

    started = time.perf_counter()
    services = build_services(settings)
    app = create_app()
    start_s = time.perf_counter() - started
    loaded = {"modules": sum(n == "engine" or n.startswith("engine.") for n in sys.modules), "rss_mb": _rss_mb()}
    from fastapi.testclient import TestClient

    _mark("started")
    with TestClient(app, client=("127.0.0.1", 50000)) as client:     # the real lifespan: jobs, warm-up, stop
        _mark("lifespan up")
        asked = time.perf_counter()
        client.get("/api/config")
        first_s, config_s = time.perf_counter() - STARTED, time.perf_counter() - asked
        _mark("first request")
        check = _features_check(app, services, settings, client)
    _mark("lifespan down")
    result = {"profile": profile, "start_s": round(start_s, 3), "first_request_s": round(first_s, 3),
              "config_request_s": round(config_s, 3), **loaded, "features": check}
    if sizes:
        result["turns"] = _turns(services, sizes, turns)
        result["rss_after_turns_mb"] = _rss_mb()
    _mark("measured")
    return result


# --------------------------------------------------------------------------- #
# The parent: one fresh process per profile
# --------------------------------------------------------------------------- #

def run_profile(profile: str, sizes: list[int], turns: int, timeout: float = 1800) -> dict:
    with tempfile.TemporaryDirectory(prefix="carlegid_profile_budget_") as folder:
        command = [sys.executable, str(Path(__file__).resolve()), "--child", profile, "--folder", folder,
                   "--sizes", *map(str, sizes), "--turns", str(turns)]
        done = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=timeout,
                              env={**os.environ, "CARLEGID_PROGRAM_AUTODETECT": "0"})
    if done.returncode:
        raise RuntimeError(f"profile {profile} failed:\n{done.stderr[-3000:]}")
    return json.loads(done.stdout.strip().splitlines()[-1])


def table(results: list[dict]) -> str:
    lines = ["profile   start s  first s  modules  RSS MB  routers  tools  jobs  mismatches"]
    for r in results:
        f = r["features"]
        lines.append(f"{r['profile']:9s} {r['start_s']:7.2f}  {r['first_request_s']:7.2f}  {r['modules']:7d}  "
                     f"{r['rss_mb']:6.0f}  {f['routers']:7d}  {f['tools']:5d}  {f['jobs']:4d}  {len(f['mismatches'])}")
    sizes = sorted({int(size) for r in results for size in r.get("turns", {})})
    if sizes:
        lines.append("")
        lines.append("profile   messages  ms median  p90     max     loop lag ms  commits/turn")
        for r in results:
            for size in sizes:
                t = r["turns"][str(size)]
                lines.append(f"{r['profile']:9s} {size:8d}  {t['ms']['median']:9.1f}  {t['ms']['p90']:6.1f}  "
                             f"{t['ms']['max']:6.1f}  {t['loop_lag_ms']:11.1f}  {t['commits_per_turn']:12}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--profiles", nargs="+", choices=list(PROFILES), default=list(PROFILES))
    parser.add_argument("--sizes", nargs="*", type=int, default=list(SIZES))
    parser.add_argument("--turns", type=int, default=TURNS)
    parser.add_argument("--json", default="")
    parser.add_argument("--child", choices=list(PROFILES), help=argparse.SUPPRESS)
    parser.add_argument("--folder", default="", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.child:
        print(json.dumps(child(Path(args.folder), args.child, args.sizes, args.turns)), flush=True)
        os._exit(0)            # the engine's daemon threads and executors are not waited for: the numbers are out
    results = []
    for profile in args.profiles:
        results.append(run_profile(profile, args.sizes, args.turns))
        print(f"{profile}: done", file=sys.stderr, flush=True)
    print(table(results))
    if args.json:
        Path(args.json).write_text(json.dumps(results, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
