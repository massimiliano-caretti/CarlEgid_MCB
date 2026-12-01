"""
The whole-request latency bench (TODO.md LAUNCH PLAN L2.1; plan eval/plans/l2-whole-request.yaml): what a person
waits for, not a single call -- time to the first token and total time of whole requests, by class and load state,
through CarlEgid's real chat API on the running engine.

  CLASSES  one_line (a short question), chat_memory (a personal question that reads memories), light_code (a code
           question in a chat with no project), coding_task (bench/suite_micro m01 fixed in a temporary copy),
           agent_task (a computation a domain agent owns)
  LOADS    idle; coding_busy (a coding turn running in another chat when the request starts); two_chats (a second
           light request sent at the same moment)
  RECORD   per run: ttft_s, total_s, the turn's preparation share (the engine's turn-phase timings, I219-5), whether
           the CPU lane answered; per cell p50 / p90 / max with a bootstrap interval of p90; the ledger
           (engine/maintenance/evaluation/ledger.py) with the model digests (`ollama show`).

Runs only on a free machine with the engine started (a GPU job: many minutes). Every temporary chat is deleted.
The engine: CARLEGID_ENGINE, CARLEGID_ENGINE_URL or the settings file CARLEGID_CONFIG names (a staging copy,
scripts/dev/staging.py), else the live one on https (engine_from_environment).

    python bench/latency/whole_request_bench.py --runs 30 --model qwen3.5:4b [--classes one_line,coding_task]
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


def live_chats(bases: tuple[str, ...] = LIVE_ENGINES) -> list[str]:
    """Chats with a turn in progress on the live CarlEgid (GET /api/chat-active/all); [] when it does not answer."""
    for base in bases:                      # an https call to a plain-http engine fails at once, before it runs
        try:
            response = httpx.get(f"{base.rstrip('/')}/api/chat-active/all", verify=False, timeout=10)
        except httpx.HTTPError:
            continue
        if response.status_code == 200:
            return list((response.json() or {}).get("conversation_ids") or [])
    return []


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
                client.post(f"{ENGINE}/api/permissions/{event['request_id']}", json={"decision": "allow"})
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


def run_once(client: httpx.Client, cls: str, load: str, model: str, work: Path) -> dict:
    folder = _copy_micro(work) if cls == "coding_task" else None
    chat = _chat(client, folder)
    background = None
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        if load == "coding_busy":
            busy_chat = _chat(client, _copy_micro(work))
            background = pool.submit(send, httpx.Client(verify=VERIFY, timeout=1800), busy_chat, model, CLASSES["coding_task"])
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
        client.delete(f"{ENGINE}/api/conversations/{chat}")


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


def main(argv: list[str] | None = None) -> int:
    from engine.maintenance.evaluation import ledger, plans

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--model", required=True)
    parser.add_argument("--runs", type=int, default=0, help="0 = the plan's sample size")
    parser.add_argument("--classes", default=",".join(CLASSES))
    parser.add_argument("--loads", default=",".join(LOADS))
    parser.add_argument("--run", default="")
    args = parser.parse_args(argv)
    plan = plans.load(PLAN)
    runs = args.runs or int(plan["sample"]["n"])
    cells: dict[str, list[dict]] = {}
    with tempfile.TemporaryDirectory() as folder, httpx.Client(verify=VERIFY, timeout=1800) as client:
        for load in args.loads.split(","):                 # interleaved: each cell's runs spread over the session
            for _ in range(runs):
                for cls in args.classes.split(","):
                    cells.setdefault(f"{cls}/{load}", []).append(run_once(client, cls, load, args.model, Path(folder)))
                    print(cls, load, cells[f"{cls}/{load}"][-1], flush=True)
    summary = {cell: summarise(rows) for cell, rows in cells.items()}
    ledger.record(PLAN, args.run or f"{args.model.replace(':', '-')}-{time.strftime('%Y%m%d-%H%M')}",
                  {"cells": cells, "summary": summary}, summary, {args.model: model_digest(args.model)})
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
