"""
The idle-time distillation of subtask experiences by the main model (RSN-9, engine/agents/reasoning/experience/
distill.py), behind the switch reasoning.idle_distillation, OFF: while it is off this script exits at once and
starts nothing. It is never run live without the owner's word (a GPU job).

When on, a timer may call it during the night, as scripts/eval/lab_idle.py: it starts only inside lab.idle_window,
with tonight's idle budget left (lab.idle_max_minutes, shared with the lab's idle runs: <data>/lab/<user>/idle.jsonl),
nobody chatting on the live CarlEgid (scripts/bench/live_chat_guard.py), no owner's pause of the trials and no trials
run alive (scripts/trials/owner_pause.py), a computer not busy, the shared GPU lock free (agent.deep_review_gpu_lock,
held for the whole run) and the main model (ollama.default_model) either loaded already or nothing loaded at all:
it never evicts a chat model. The work runs as a child process watched every POLL_S seconds (lab idle.supervise): a
chat that starts, the owner's pause or the end of the budget stops it AT ONCE.

The child reads the user's verified lab runs (<data>/lab/<user>/runs.jsonl; never a chat), asks the main model for
candidate entries, one call per run, and stores them as CANDIDATES (subtask_experiences): none is retrieved before
the LAB-2c validation (promotion.py) promotes it.

    python scripts/eval/reasoning_distill.py [--user ID] [--dry-run]

--dry-run says whether a run would start now and why, and starts nothing. Exit 0 always (a refusal is not an error).
"""

from __future__ import annotations

import argparse
import asyncio
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT, ROOT / "scripts" / "eval", ROOT / "scripts" / "bench", ROOT / "scripts" / "trials"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
import lab_idle  # noqa: E402  (the lab's idle rules: live chats, the owner's pause, the trials)

STATE_FILE = "distilled.json"        # the source keys already distilled, in the user's lab folder
STEP = "reasoning_distill"


def policy_of(settings):
    """The lab's idle policy with this job's switch: the same window, budget and load limit."""
    from engine.agents.lab import idle

    lab = settings.lab
    return idle.IdlePolicy(bool(getattr(settings.reasoning, "idle_distillation", False)), str(lab.idle_window),
                           float(lab.idle_max_minutes), float(lab.idle_max_load_per_cpu))


async def gpu_problem(settings) -> str:
    """"" when the main model can run without evicting anything, else why not (distill.gpu_reason, then the
    residency policy's memory check)."""
    from engine.agents.reasoning.experience.distill import gpu_reason
    from engine.llm.backends.ollama_client import OllamaClient
    from engine.llm.residency.residency import ResidencyPolicy

    model = settings.ollama.default_model
    residency = ResidencyPolicy(OllamaClient(settings.ollama.base_url))
    reason = gpu_reason(await residency.loaded(), model)
    if not reason and not await residency.fits_alongside(model):
        reason = "not enough free GPU memory for the main model"
    return reason


def decision(settings, files) -> dict:
    from engine.agents.lab import idle

    policy = policy_of(settings)
    chats = lab_idle.guard.live_chats() if policy.enabled else []          # off: nothing is even asked
    paused = policy.enabled and (lab_idle.guard.OWNER_PAUSE in chats or bool(lab_idle._trials_state()))
    found = idle.decide(policy, datetime.now(), files.idle_runs(), chats=chats, paused=paused,
                        load=os.getloadavg()[0] if hasattr(os, "getloadavg") else 0.0, cpus=os.cpu_count() or 1)
    if found["ok"]:
        problem = asyncio.run(gpu_problem(settings))
        if problem:
            found.update(ok=False, reason=problem)
    return found


async def child(settings, user: str | None) -> int:
    """The work: candidates from the runs not yet distilled, stored; the done keys saved after every call."""
    from engine.agents.lab.lab_files import LabFiles
    from engine.agents.reasoning.experience.distill import ANSWER_TOKENS, distill
    from engine.agents.reasoning.experience.store import ExperienceStore
    from engine.agents.replay.records import read_json, write_json
    from engine.llm.backends.ollama_client import OllamaClient
    from engine.storage.database import Database

    files = LabFiles(settings.paths.data_dir, user)
    state_path = files.folder / STATE_FILE
    done = set((read_json(state_path) or {}).get("done") or [])
    model, client = settings.ollama.default_model, OllamaClient(settings.ollama.base_url)
    store = ExperienceStore(Database(settings.paths.database_file, settings.paths.conversations_file))

    async def ask(prompt: str) -> str:
        reply = await client.chat(model, [{"role": "user", "content": prompt}], think=False,
                                  options={"temperature": 0, "num_predict": ANSWER_TOKENS})
        return str((reply or {}).get("content") or "")

    for record in files.runs():                         # one run at a time: a stop loses at most the call running
        report = await distill([record], ask, model, done)
        for candidate in report.candidates:
            store.add(candidate)
        if report.done:
            done.update(report.done)
            write_json(state_path, {"format": 1, "done": sorted(done)})
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--user", default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    from engine.agents.lab import idle
    from engine.agents.lab.lab_files import LabFiles
    from engine.agents.reasoning.experience.store import ExperienceStore  # noqa: F401  (fails early when broken)
    from engine.assistant.scheduler.deep_review import take_gpu_lock
    from engine.core.ids import utc_now_iso
    from engine.core.settings import get_settings

    settings = get_settings()
    if not getattr(settings.reasoning, "idle_distillation", False):
        print("Idle distillation not started: off (reasoning.idle_distillation)")
        return 0
    if args.child:
        return asyncio.run(child(settings, args.user))
    files = LabFiles(settings.paths.data_dir, args.user)
    found = decision(settings, files)
    if not found["ok"] or args.dry_run:
        print(f"Idle distillation {'possible' if found['ok'] else 'not started'}: {found['reason'] or 'ready'}"
              f" (budget left {found['budget_s']} s)")
        return 0
    held, lock = take_gpu_lock(str(getattr(settings.agent, "deep_review_gpu_lock", "") or ""))
    if not held:
        print("Idle distillation not started: the shared GPU lock is held")
        return 0
    try:
        started_at, started = utc_now_iso(), time.monotonic()
        command = [sys.executable, str(Path(__file__).resolve()), "--child", *(["--user", args.user] if args.user else [])]
        process = subprocess.Popen(command, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        outcome = idle.supervise(process.poll, lambda: lab_idle._stop(process), lab_idle._busy, found["budget_s"])
        files.add_idle_run({"format": 1, "night": found["night"], "started_at": started_at, "step": STEP, **outcome})
        print(f"Idle distillation: {outcome['outcome']} after {round(time.monotonic() - started, 1)} s")
    finally:
        if lock is not None:
            lock.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
