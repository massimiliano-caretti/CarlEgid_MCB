"""
The whole-request latency bench (TODO.md LAUNCH PLAN L2.1; plan eval/plans/l2-whole-request.yaml): what a person
waits for, not a single call -- time to the first token and total time of whole requests, by class and load state,
through CarlEgid's real chat API on the running engine.

  CLASSES  one_line (a short question), chat_memory (a personal question that reads memories), light_code (a code
           question in a chat with no project), coding_task (bench/suite_micro m01 fixed in a temporary copy),
           agent_task (a computation a domain agent owns)
  LOADS    idle; coding_busy (a coding turn running in another chat when the request starts, on --busy-model,
           default --model); two_chats (a second light request sent at the same moment)
  RECORD   per run: ttft_s, total_s, the turn's preparation share (the engine's turn-phase timings, I219-5), whether
           the CPU lane answered; per cell p50 / p90 / max with a bootstrap interval of p90; the ledger
           (engine/maintenance/evaluation/ledger.py) with the model digests (`ollama show`).

Runs only on a free machine with a STAGING engine started (a GPU job: many minutes): it writes chats, so it refuses
the live engine (scripts/bench/live_chat_guard.py; --allow-live overrides), waits while someone chats on the live
CarlEgid, and a run a live chat overlapped (its staging turn stopped: yielded) is discarded and run again, never
counted. agent_task runs only when the engine's profile has the domain agents on. Every temporary chat is deleted;
Ctrl+C or SIGTERM records the runs done so far as <run>-partial. --dry-run checks everything and sends nothing.
The engine: CARLEGID_ENGINE, CARLEGID_ENGINE_URL or the settings file CARLEGID_CONFIG names (a staging copy,
scripts/dev/staging.py), else the live one on https (engine_from_environment).

    CARLEGID_ENGINE=https://127.0.0.1:8783 CARLEGID_AUTHORITY=<staging>/data/tls/authority/authority.pem \
        python bench/latency/whole_request_bench.py --runs 30 --model qwen3.5:4b [--classes one_line,coding_task]

The CPU lane (server.light_lane, engine/llm/residency/cpu_lane.py) answers a light turn that would wait for ANOTHER
model: it never takes a model a running turn uses. With coding_busy on --model itself (the default) a light request
waits for its own model and the lane never answers (the run of 2026-12-08: lane False in every row); its lane_on /
lane_off comparison needs --busy-model, a model that cannot stay loaded beside --model on the GPU.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(1, str(ROOT / "scripts" / "bench"))

from live_chat_guard import NoGuard, bench_guard, live_chats, live_engine_problem, stop_on_sigterm  # noqa: E402

DEFAULT_ENGINE = "https://127.0.0.1:8780"
# The live CarlEgid the benches share the GPU with: TLS or not, as server.https / lan_access set it
LIVE_ENGINES = ("https://127.0.0.1:8780", "http://127.0.0.1:8780")


def engine_from_environment(environ: dict | None = None) -> str:
    """
    The engine the bench talks to: CARLEGID_ENGINE, else CARLEGID_ENGINE_URL (what scripts/dev/staging.py's `env`
    exports), else the engine of the settings file CARLEGID_CONFIG names (a staging copy: its port and scheme), else
    the live engine on https.
    """
    environ = os.environ if environ is None else environ
    explicit = environ.get("CARLEGID_ENGINE") or environ.get("CARLEGID_ENGINE_URL")
    if explicit:
        return explicit.rstrip("/")
    config = environ.get("CARLEGID_CONFIG")
    if config:
        sys.path.insert(0, str(ROOT / "integrations" / "cli"))
        from carlegid_cli.client import engine_url_from_settings

        return engine_url_from_settings(Path(config)).rstrip("/")
    return DEFAULT_ENGINE


class LiveChatStillRunning(RuntimeError):
    """wait_live_idle's max_wait_s passed with a chat still running on the live CarlEgid: the bench stops."""


def wait_live_idle(bases: tuple[str, ...] = LIVE_ENGINES, poll_s: float = 15.0, max_wait_s: float | None = None,
                   chats=live_chats, sleep=time.sleep, say=print) -> float:
    """
    The GPU is shared with the owner's CarlEgid: waits while someone chats there (polled every poll_s) and returns
    the seconds waited. Called before every bench turn, so a run yields between turns. A bench never runs while the
    owner chats: with no max_wait_s it waits as long as the chat lasts; past max_wait_s it raises
    LiveChatStillRunning (the run stops) instead of going on.
    """
    waited = 0.0
    while bases and chats(bases):
        if max_wait_s is not None and waited >= max_wait_s:
            raise LiveChatStillRunning(f"the live CarlEgid is still chatting after {waited:.0f} s")
        if not waited:
            say("a chat is running on the live CarlEgid: waiting until it ends", flush=True)
        sleep(poll_s)
        waited += poll_s
    return waited


# The engine answers on https with CarlEgid's own local authority (engine/core/platform/tls.py): verified with it
ENGINE = engine_from_environment()
AUTHORITY = Path(os.environ.get("CARLEGID_AUTHORITY") or ROOT / "data" / "tls" / "authority" / "authority.pem")
VERIFY: str | bool = str(AUTHORITY) if AUTHORITY.is_file() else True
PLAN = "l2-whole-request"
MICRO = ROOT / "bench" / "suite_micro" / "m01_clamp_order"
CLASSES = {
    "one_line": "che ore sono a Tokyo?",
    "chat_memory": "ti ricordi cosa ti ho raccontato del mio viaggio?",
    "light_code": "come si legge un file di testo riga per riga in Python?",
    "coding_task": "clamp(5, 10, 0) returns 10 instead of 5. As its docstring says, the two bounds may be given in "
                   "either order. Fix rangeutil/clamp.py.",
    "agent_task": "calcola media e deviazione standard di 3, 5, 7, 11 e 13",
}
LOADS = ("idle", "coding_busy", "two_chats")


def send(client: httpx.Client, chat: str, model: str, message: str) -> dict:
    """One request; {ttft_s, total_s, lane} (lane: the CPU lane's status line was seen)."""
    body = {"conversation_id": chat, "message": message, "model": model, "think": False, "computer_access": True,
            "full_access": False, "freeze_memory": True, "self_note": False, "language": "it"}
    started, first, lane = time.perf_counter(), None, False
    with client.stream("POST", f"{ENGINE}/api/chat", json=body) as response:
        response.raise_for_status()
        for line in response.iter_lines():
            if not line.startswith("data:"):
                continue
            event = json.loads(line[5:])
            kind = event.get("type")
            if kind == "token" and first is None:
                first = time.perf_counter() - started
            elif kind == "status" and "CPU" in str(event.get("text") or ""):
                lane = True
            elif kind == "permission_request":
                client.post(f"{ENGINE}/api/permissions/{event['request_id']}", json={"decision": "allow_once"})
            elif kind == "done":
                break
    total = time.perf_counter() - started
    return {"ttft_s": round(first if first is not None else total, 2), "total_s": round(total, 2), "lane": lane}


def _chat(client: httpx.Client, folder: Path | None = None) -> str:
    chat = client.post(f"{ENGINE}/api/conversations", json={"temporary": True}).json()["id"]
    if folder is not None:
        client.patch(f"{ENGINE}/api/conversations/{chat}", json={"code_folder": str(folder)}).raise_for_status()
    return chat


def messages(client: httpx.Client, chat: str) -> list[dict]:
    """The stored messages of a chat (GET /api/conversations/{id}: ConversationDetail.messages)."""
    response = client.get(f"{ENGINE}/api/conversations/{chat}", timeout=30)
    response.raise_for_status()
    return list(response.json().get("messages") or [])


def _copy_micro(base: Path) -> Path:
    target = base / f"m01-{time.monotonic_ns()}"
    shutil.copytree(MICRO / "repo", target)
    subprocess.run(["git", "init", "-q"], cwd=target, check=False)
    return target


def lane_note(model: str, busy_model: str) -> str:
    """Why coding_busy cannot measure the CPU lane ("" = it can): its coding turn holds the measured model itself."""
    if busy_model != model:
        return ""
    return (f"coding_busy runs on {model} itself: a light request waits for its own model and the CPU lane never "
            "answers it (it never takes a running model); --busy-model <a model that cannot stay loaded beside it> "
            "measures the lane")


def run_once(client: httpx.Client, cls: str, load: str, model: str, work: Path, busy_model: str = "") -> dict:
    folder = _copy_micro(work) if cls == "coding_task" else None
    chat = _chat(client, folder)
    background, other = None, None
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        if load == "coding_busy":
            other = _chat(client, _copy_micro(work))
            background = pool.submit(send, httpx.Client(verify=VERIFY, timeout=1800), other, busy_model or model,
                                     CLASSES["coding_task"])
            time.sleep(5)                                  # the coding turn holds the model when this one starts
        elif load == "two_chats":
            other = _chat(client)
            background = pool.submit(send, httpx.Client(verify=VERIFY, timeout=900), other, model, CLASSES["one_line"])
        result = send(client, chat, model, CLASSES[cls])
        if background is not None:
            background.result(timeout=1800)
        return result
    finally:
        pool.shutdown(wait=False)
        for name in (chat, other):                         # the load's own chat too
            if name:
                client.delete(f"{ENGINE}/api/conversations/{name}")


def p90(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, int(0.9 * len(ordered) + 0.5) - 1))]


def summarise(rows: list[dict]) -> dict:
    import numpy as np

    totals = [row["total_s"] for row in rows]
    draw = np.random.default_rng(12345)
    boot = [p90(list(draw.choice(totals, len(totals)))) for _ in range(2000)]
    return {"n": len(rows), "ttft_p50": statistics.median(row["ttft_s"] for row in rows),
            "total_p50": statistics.median(totals), "total_p90": p90(totals), "total_max": max(totals),
            "total_p90_ci": [float(np.quantile(boot, 0.025)), float(np.quantile(boot, 0.975))],
            "lane_share": sum(row["lane"] for row in rows) / len(rows)}


def model_digest(model: str) -> str:
    found = subprocess.run(["ollama", "show", model, "--modelfile"], capture_output=True, text=True, timeout=60)
    line = next((item for item in found.stdout.splitlines() if item.startswith("FROM ")), "")
    return line.split("sha256-")[-1][:16] if "sha256-" in line else line[5:].strip()


def not_in_profile(features: dict, classes: list[str]) -> dict[str, str]:
    """{class: why it is not run}: agent_task needs the domain agents, which the profile may leave off (pure: tested)."""
    active = {item["name"] for item in features.get("features", []) if item.get("active")}
    if "agent_task" in classes and "agents" not in active:
        return {"agent_task": f"not in profile ({features.get('profile', '?')}: no agents)"}
    return {}


def preflight(client: httpx.Client, model: str, cells: list[str], runs: int, busy_model: str = "") -> dict:
    """What --dry-run prints: the engine answers, the models are installed, who chats live, how many requests."""
    busy_model = busy_model or model
    return {"engine": ENGINE, "verify": str(VERIFY), "model_digest": model_digest(model) or "NOT INSTALLED",
            "busy_model": busy_model, "busy_model_digest": model_digest(busy_model) or "NOT INSTALLED",
            "cpu_lane": lane_note(model, busy_model) or "measurable", "live_chats_now": len(live_chats()),
            "cells": cells, "runs_per_cell": runs, "requests": len(cells) * runs}


def main(argv: list[str] | None = None) -> int:
    from engine.maintenance.evaluation import ledger, plans

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--model", required=True)
    parser.add_argument("--busy-model", default="", help="the coding_busy load's model ('' = --model: no CPU lane)")
    parser.add_argument("--runs", type=int, default=0, help="0 = the plan's sample size")
    parser.add_argument("--classes", default=",".join(CLASSES))
    parser.add_argument("--loads", default=",".join(LOADS))
    parser.add_argument("--run", default="")
    parser.add_argument("--dry-run", action="store_true", help="check the engine, the model and the cells; send nothing")
    parser.add_argument("--allow-live", action="store_true", help="run on the live engine (writes into its data)")
    args = parser.parse_args(argv)
    busy_model = args.busy_model or args.model
    if (problem := live_engine_problem(ENGINE)) and not args.allow_live:
        print(problem, file=sys.stderr)
        return 2
    plan = plans.load(PLAN)
    runs = args.runs or int(plan["sample"]["n"])
    cells: dict[str, list[dict]] = {}
    stop_on_sigterm()
    guard, partial = NoGuard(), ""                 # the real guard starts after --dry-run
    with tempfile.TemporaryDirectory() as folder, httpx.Client(verify=VERIFY, timeout=1800) as client:
        skipped = not_in_profile(client.get(f"{ENGINE}/api/features").json(), args.classes.split(","))
        classes = [cls for cls in args.classes.split(",") if cls not in skipped]
        for cls, why in skipped.items():
            print(cls, why, flush=True)
        if args.dry_run:
            names = [f"{cls}/{load}" for load in args.loads.split(",") for cls in classes]
            print(json.dumps(preflight(client, args.model, names, runs, busy_model), indent=1))
            return 0
        if "coding_busy" in args.loads.split(",") and (note := lane_note(args.model, busy_model)):
            print("note:", note, flush=True)
        guard = bench_guard(ENGINE)                # nothing to yield to with --allow-live on the live engine
        try:
            for load in args.loads.split(","):             # interleaved: each cell's runs spread over the session
                for _ in range(runs):
                    for cls in classes:
                        row = guard.measure(lambda: run_once(client, cls, load, args.model, Path(folder), busy_model),
                                            httpx.HTTPError)       # a run a live chat overlapped: run again
                        cells.setdefault(f"{cls}/{load}", []).append(row)
                        print(cls, load, row, flush=True)
        except KeyboardInterrupt:
            partial = "-partial"
            print("stopped: recording the runs done so far", flush=True)
        finally:
            guard.close()
    summary = {cell: summarise(rows) for cell, rows in cells.items()}
    summary["_run"] = {"not_run": skipped, "live": guard.summary(), "stopped_early": bool(partial),
                       "busy_model": busy_model}
    if cells:
        digests = {name: model_digest(name) for name in dict.fromkeys((args.model, busy_model))}
        ledger.record(PLAN, (args.run or f"{args.model.replace(':', '-')}-{time.strftime('%Y%m%d-%H%M')}") + partial,
                      {"cells": cells, "summary": summary}, summary, digests)
    print(json.dumps(summary, indent=1))
    return 130 if partial else 0


if __name__ == "__main__":
    raise SystemExit(main())
