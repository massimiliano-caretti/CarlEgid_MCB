"""
What a start of the engine loads (I217 M2 g): engine modules, the domain agents' modules, their tools modules and
agent.py files, peak RSS and seconds, of a full start (build_services + create_app, the full profile) and of a start
followed by two scripted chat turns and /api/ready, each in a fresh process, offline (the test suite's isolated
settings, a scripted model, the network guard): no real data, no model, no network.

    python scripts/dev/start_load.py [--repeat 7] [--json out.json] [--modules domains.txt]

Medians over --repeat runs (one discarded warm-up run first: the files cached by the OS). Module counts are exact
(the sorted set of the values of every run is printed: one value when the runs agree); seconds and RSS are noisy on a
busy machine, so compare medians of the same number of runs on the same machine, before and after a change.
--modules writes the engine.domains modules of one start, to see WHICH modules a change added or removed.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODES = ("start", "turns")


def _rss_mb() -> float:
    try:
        with open("/proc/self/status", encoding="utf-8") as status:
            for line in status:
                if line.startswith("VmRSS:"):
                    return round(int(line.split()[1]) / 1024, 1)
    except OSError:
        pass
    import resource                                  # not Linux: the peak resident size (kB on Linux, bytes on macOS)

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(peak / (1024 * 1024 if sys.platform == "darwin" else 1024), 1)


def loaded() -> dict:
    """The engine modules imported now and the RSS."""
    engine = [name for name in sys.modules if name == "engine" or name.startswith("engine.")]
    domains = [name for name in engine
               if name.startswith("engine.domains.") and not name.startswith("engine.domains.framework")]
    return {"engine": len(engine), "domains": len(domains), "agent_py": sum(n.endswith(".agent") for n in domains),
            "tools_mods": sum(".tools" in n or n.endswith(".main_tools") for n in domains), "rss_mb": _rss_mb()}


def child(folder: Path, mode: str, modules_file: str = "") -> dict:
    """One start (and two turns in mode "turns") in THIS process: what it loaded and how long it took."""
    sys.path.insert(0, str(ROOT))
    from tests.support import network_guard

    network_guard.install()
    import tests.conftest as setup                   # the suite's isolated settings (no real data)

    folder.mkdir(parents=True, exist_ok=True)
    config = setup.write_isolated_config(folder)
    config.write_text(config.read_text(encoding="utf-8") + "\nfeatures:\n  profile: full\n", encoding="utf-8")
    os.environ["CARLEGID_CONFIG"] = str(config)
    started = time.perf_counter()
    from engine.core import settings as settings_module

    settings_module.get_settings.cache_clear()
    settings = settings_module.get_settings()
    # the product's own switches the tests turn on (tests/conftest.py): measured as CarlEgid ships them
    import yaml
    shipped = (yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8")) or {}).get("agent") or {}
    settings.agent.domain_agents = bool(shipped.get("domain_agents", settings.agent.domain_agents))
    settings.ensure_directories()
    from engine.app.container import build_services
    from engine.main import create_app

    services = build_services(settings)
    app = create_app()
    out = {"mode": mode, "start_s": round(time.perf_counter() - started, 3), "start": loaded()}
    if mode == "turns":
        out.update(_turns(services, app))
    if modules_file:
        Path(modules_file).write_text("\n".join(sorted(n for n in sys.modules if n.startswith("engine.domains."))),
                                      encoding="utf-8")
    return out


def _turns(services, app) -> dict:
    """Two scripted chat turns and /api/ready: seconds, what is loaded after them, the answers (a sanity check)."""
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
    from engine.llm.catalogue.model_registry import ModelInfo
    from tests.support.reliability_chat import MODEL, ScriptedModel, drain, final_chunk

    started = time.perf_counter()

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
    services.ollama.chat_stream = ScriptedModel([[final_chunk("One.")], [final_chunk("Two.")]])
    runner = ChatRunner(services)
    chat = services.conversations.create_conversation(model=MODEL)

    async def turns():
        for text in ("hello", "again"):
            await drain(runner.stream_turn(ChatTurnRequest(conversation_id=chat["id"], message=text, model=MODEL)))

    asyncio.run(turns())
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        client.get("/api/ready").json()
    return {"turns_s": round(time.perf_counter() - started, 3), "after": loaded(),
            "answers": [m["content"] for m in services.conversations.list_messages(chat["id"])
                        if m["role"] == "assistant"],
            "tools": len(services.tools.all())}


def run_child(folder: Path, mode: str, modules_file: str = "") -> dict:
    command = [sys.executable, str(Path(__file__).resolve()), "--child", mode, "--folder", str(folder)]
    if modules_file:
        command += ["--modules", modules_file]
    done = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError(f"{mode} run failed:\n{done.stderr[-3000:]}")
    return json.loads(done.stdout.strip().splitlines()[-1])


def summary(runs: dict[str, list[dict]]) -> dict:
    """Medians of the timings and RSS, the set of values of the exact counts, of every mode's runs."""
    report: dict = {}
    starts, turns = runs.get("start", []), runs.get("turns", [])
    if starts:
        report["start_s"] = statistics.median(r["start_s"] for r in starts)
        report["start_rss_mb"] = statistics.median(r["start"]["rss_mb"] for r in starts)
        for key in ("engine", "domains", "tools_mods", "agent_py"):
            report[f"start_{key}"] = sorted({r["start"][key] for r in starts})
    if turns:
        report["turns_only_s"] = statistics.median(r["turns_s"] for r in turns)
        report["turns_total_s"] = statistics.median(r["start_s"] + r["turns_s"] for r in turns)
        report["turns_rss_mb"] = statistics.median(r["after"]["rss_mb"] for r in turns)
        for key in ("engine", "domains", "tools_mods", "agent_py"):
            report[f"turns_{key}"] = sorted({r["after"][key] for r in turns})
        report["answers"] = turns[0]["answers"]
        report["tools"] = turns[0]["tools"]
    report["runs"] = max(len(starts), len(turns))
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--repeat", type=int, default=7, help="runs of each mode (medians)")
    parser.add_argument("--modes", nargs="+", choices=MODES, default=list(MODES))
    parser.add_argument("--json", default="", help="write the report here too")
    parser.add_argument("--modules", default="", help="write the engine.domains modules of one start here")
    parser.add_argument("--child", choices=MODES, help=argparse.SUPPRESS)
    parser.add_argument("--folder", default="", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.child:
        print(json.dumps(child(Path(args.folder), args.child, args.modules)))
        return 0
    runs: dict[str, list[dict]] = {mode: [] for mode in args.modes}
    with tempfile.TemporaryDirectory(prefix="carlegid_start_load_") as folder:
        run_child(Path(folder) / "g", "start", args.modules)            # warm-up (and the module list), not counted
        for _ in range(max(1, args.repeat)):
            for mode in args.modes:
                runs[mode].append(run_child(Path(folder) / "g", mode))
    text = json.dumps(summary(runs), indent=1)
    print(text)
    if args.json:
        Path(args.json).write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
