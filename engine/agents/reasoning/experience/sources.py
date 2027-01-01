"""
The verified runs CarlEgid learns from (RSN-8 entries, RSN-9's distillation, RSN-DATA's rows): ONE line per seeded
lab run, written by the lab's task runner (scripts/eval/lab_tasks.py run_task) and kept with the user's lab files
(<data>/lab/<user>/runs.jsonl, LabFiles.add_run by scripts/eval/lab_ab.py). Never a chat: a record comes only from a
lab case run on an isolated engine; a private chat never becomes a record.

  {"format": 1, "source": "lab" | "pilot", "case_id", "set", "seed", "arm", "model", "live",
   "verified": the hidden tests passed, "workflow": the Workflow Examples' verdict on the run ("" = a verified
   workflow, else why not: workflow_examples.rejection), "seconds", "tokens", "exposure": the reasoning layer's record
   of the turn (exposure.Exposure.to_dict(), {} when it did not run), "steps": the steps that worked
   (workflow_examples.compact_steps, scrubbed; [] for an unseen case), "actions": the tool calls with their arguments
   (RSN-M1's uptake of the hint: reasoning/counters.py; scrubbed, capped; [] for an unseen case)}

admissible() says whether a record may teach: live (the real model; never the lab's scripted reference agent, which
only writes the reference solution), verified, a lab or pilot run, and never an unseen or held-out task
(excluded_ids: eval/lab/task_split.json's unseen set and eval/reasoning/split.json's held-out problems).
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[4]
TASK_SPLIT = ROOT / "eval" / "lab" / "task_split.json"
REASONING_SPLIT = ROOT / "eval" / "reasoning" / "split.json"
RECORD_FORMAT = 1
MAX_ACTIONS, ACTION_CHARS = 80, 600            # a run's tool calls kept for RSN-M1 (the beginning: the decision)
SOURCES = ("lab", "pilot")
SCRIPTED_MODELS = ("lab-scripted",)           # engine/agents/lab/scripted.py SCRIPTED_MODEL: the reference agent


@lru_cache(maxsize=4)
def excluded_ids(task_split: str = str(TASK_SPLIT), reasoning_split: str = str(REASONING_SPLIT)) -> frozenset[str]:
    """Every task id nothing may learn from: the lab's unseen cases and the reasoning benchmark's held-out problems."""
    lab = json.loads(Path(task_split).read_text(encoding="utf-8"))
    reasoning = json.loads(Path(reasoning_split).read_text(encoding="utf-8"))
    unseen = {case_id for case_id, case_set in (lab.get("cases") or {}).items() if case_set == "unseen"}
    return frozenset(unseen | set(reasoning.get("held_out") or []))


def source_key(record: dict) -> str:
    return f"{record.get('case_id')}#{record.get('seed')}"


def case_of(key: str) -> str:
    """The case id of a source key ("<case id>#<seed>")."""
    return str(key).rsplit("#", 1)[0]


def rejection(record: dict, excluded: frozenset[str] | None = None) -> str:
    """Why the record may not teach ("" = it may): module docstring."""
    excluded = excluded_ids() if excluded is None else excluded
    if record.get("format") != RECORD_FORMAT or record.get("source") not in SOURCES:
        return "not a lab run"
    if record.get("case_id") in excluded or record.get("set") == "unseen":
        return "unseen or held out"
    if not record.get("live") or record.get("model") in SCRIPTED_MODELS:
        return "not the real model"
    if not record.get("verified"):
        return "not verified"
    return ""


def admissible(records: list[dict], excluded: frozenset[str] | None = None) -> list[dict]:
    return [r for r in records if not rejection(r, excluded)]


def _exposure(events: list[dict]) -> dict:
    """The reasoning layer's record of the turn (its trace event's "record" field), {} when it did not run."""
    for event in reversed(events):
        if event.get("kind") == "decision" and event.get("type") == "reasoning" and event.get("record"):
            try:
                return json.loads(event["record"])
            except ValueError:
                return {}
    return {}


def run_record(case: dict, seed: int, run: dict | None, state: dict, events: list[dict], *, passed: bool,
               seconds: float, model: str, live: bool, source: str = "lab") -> dict[str, Any]:
    """One seeded run's record from the isolated engine's task store (its run, state and events)."""
    from engine.agents.reasoning.counters import actions_of
    from engine.agents.tool_choice import workflow_examples as wx

    unseen = case.get("set") == "unseen"
    tokens = sum(int(e.get("prompt_tokens") or 0) + int(e.get("eval_tokens") or 0)
                 for e in events if e.get("kind") == "model_call")
    return {"format": RECORD_FORMAT, "source": source, "case_id": case.get("id"), "set": case.get("set") or "",
            "seed": int(seed), "arm": "", "model": model, "live": bool(live), "verified": bool(passed),
            "workflow": wx.rejection(run, state, events) or "", "seconds": round(float(seconds), 2), "tokens": tokens,
            "exposure": _exposure(events), "steps": [] if unseen else [wx.scrub(s) for s in wx.compact_steps(events)],
            "actions": [] if unseen else [wx.scrub(a[:ACTION_CHARS]) for a in actions_of(events)[:MAX_ACTIONS]]}
