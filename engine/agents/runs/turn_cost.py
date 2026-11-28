"""
What a turn's checks cost and what they changed: measurement only (the external review of 2026-11-21, accepted by the
owner: the criterion is the time to a CORRECT result, attempts and checks included). Nothing sent to a model changes.

One observer per chat or coding turn (attach), fed by the turn trace (turn_trace.py observers) and by the checks that
send an answer back (mark): each time a final check withdraws an answer and asks for it again (final_rewrites.py,
the echo guard, the self-claim review, the coding verification's fix rounds) the turn would have ended there, so
everything after the mark until the next mark (or the end) is that check's extra cost: model calls, their seconds and
tokens, and the wall clock (tools included). fallback(loop, check) notes that the check fired again after its rewrite
and the code applied its own fix: the rewrite did not deliver.

close(turn) adds, at the end of the turn, the model's GPU share (/api/ps size_vram / size, the residency's cached
reading: no model call), the outcome signals (status, tests after the last edit) and, per check, how much the final
answer differs from the withdrawn one (word overlap; 1.0 = the rewrite changed nothing). The summary is the run's
"turn_cost" part (task_state); scripts/eval/turn_cost_report.py reads it.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any

logger = logging.getLogger(__name__)

VERSION = 1
PART = "turn_cost"
PS_TIMEOUT_S = 1.0
MAX_CHARS = 4000                 # of the texts compared (the withdrawn answer is at most a few thousand characters)
_WORDS = re.compile(r"\w+")
# The self-claim review's actions (self_claim_review._log): a model call follows, or the code fixed the answer itself
SELF_CLAIM_REWRITES = {"regenerated": "self_claim", "searched": "self_claim_search"}
SELF_CLAIM_FALLBACKS = ("stripped", "repaired")


def check_name(flag: str) -> str:
    """'_named_noted' -> 'named', '_nudge_used' -> 'nudge' (the loop's one-per-turn flags)."""
    name = str(flag or "").strip("_")
    for tail in ("_noted", "_used"):
        if name.endswith(tail):
            name = name[: -len(tail)]
    return name or "unknown"


def overlap(before: str, after: str) -> float | None:
    """Share of words the two texts have in common (Dice on word multisets); None when either is empty."""
    first = _WORDS.findall(str(before or "")[:MAX_CHARS].lower())
    second = _WORDS.findall(str(after or "")[:MAX_CHARS].lower())
    if not first or not second:
        return None
    counts: dict[str, int] = {}
    for word in first:
        counts[word] = counts.get(word, 0) + 1
    shared = 0
    for word in second:
        if counts.get(word, 0) > 0:
            counts[word] -= 1
            shared += 1
    return round(2 * shared / (len(first) + len(second)), 3)


class TurnCost:
    """Observer of one turn's trace plus the marks of its checks (never raises)."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self.started = clock()
        self.calls = 0
        self.model_s = 0.0
        self.eval_s = 0.0
        self.tokens_in = 0
        self.tokens_out = 0
        self.num_ctx: list[int] = []
        self.kinds: dict[str, int] = {}
        self.grown = 0
        self.compactions = 0
        self.checks: dict[str, dict] = {}
        self._open: dict | None = None             # the check whose extra time runs now

    # ------------------------------------------------------------------ the trace's observer
    def on_trace_call(self, summary: dict) -> None:
        try:
            wall = float(summary.get("wall_s") or 0)
            prompt, produced = int(summary.get("prompt_eval_count") or 0), int(summary.get("eval_count") or 0)
            kind = str(summary.get("kind") or "step")
            self.calls += 1
            self.kinds[kind] = self.kinds.get(kind, 0) + 1
            self.model_s += wall
            self.eval_s += float((summary.get("durations_ns") or {}).get("eval_duration") or 0) / 1e9
            self.tokens_in += prompt
            self.tokens_out += produced
            if summary.get("num_ctx"):
                self.num_ctx.append(int(summary["num_ctx"]))
            if self._open is not None:
                self._open["calls"] += 1
                self._open["model_s"] += wall
                self._open["tokens"] += prompt + produced
        except Exception as exc:                       # a measure never breaks a turn
            logger.debug("Turn cost call not counted: %s", exc)

    def on_trace_event(self, kind: str, text: str, problem: bool, data: dict) -> None:
        try:
            if kind == "context_grown":
                self.grown += 1
            elif kind == "compaction":
                self.compactions += 1
            elif kind == "echo":
                self.mark("echo")
            elif kind == "self_claim":
                action = str(text or "").split(":", 1)[0].strip()
                if action in SELF_CLAIM_REWRITES:
                    self.mark(SELF_CLAIM_REWRITES[action])
                elif action.startswith(SELF_CLAIM_FALLBACKS):
                    self.fallback("self_claim")
        except Exception as exc:
            logger.debug("Turn cost event not counted: %s", exc)

    # ------------------------------------------------------------------ the checks
    def mark(self, check: str, draft: str = "") -> None:
        """`check` withdrew the answer `draft` and asked again: what follows is its cost."""
        now = self._clock()
        self._close_open(now)
        entry = self.checks.setdefault(check, {"fired": 0, "calls": 0, "model_s": 0.0, "wall_s": 0.0, "tokens": 0,
                                               "fallback": 0, "drafts": []})
        entry["fired"] += 1
        entry["drafts"].append(str(draft or "")[:MAX_CHARS])
        self._open = {"check": check, "since": now, "calls": 0, "model_s": 0.0, "tokens": 0}

    def fallback(self, check: str = "") -> None:
        """`check` ("" = the one whose rewrite runs now) fired again: the code fixed the answer itself."""
        entry = self.checks.get(check or (self._open or {}).get("check", ""))
        if entry is not None:
            entry["fallback"] += 1

    def _close_open(self, now: float) -> None:
        if self._open is None:
            return
        entry = self.checks[self._open["check"]]
        entry["calls"] += self._open["calls"]
        entry["model_s"] += self._open["model_s"]
        entry["tokens"] += self._open["tokens"]
        entry["wall_s"] += max(0.0, now - self._open["since"])
        self._open = None

    # ------------------------------------------------------------------ the end of the turn
    def summary(self, final_text: str = "", outcome: dict | None = None, gpu_share: float | None = None,
                model: str = "", grow_setting: bool | None = None) -> dict:
        now = self._clock()
        self._close_open(now)
        checks = {}
        for name, entry in self.checks.items():
            alike = [overlap(draft, final_text) for draft in entry["drafts"]]
            alike = [value for value in alike if value is not None]
            checks[name] = {key: (round(value, 2) if isinstance(value, float) else value)
                            for key, value in entry.items() if key != "drafts"}
            checks[name]["same_as_draft"] = round(sum(alike) / len(alike), 3) if alike else None
        extra = list(checks.values())
        return {"version": VERSION, "model": model, "seconds": round(now - self.started, 2), "calls": self.calls,
                "kinds": dict(self.kinds), "model_s": round(self.model_s, 2), "eval_s": round(self.eval_s, 2),
                "tokens_in": self.tokens_in, "tokens_out": self.tokens_out,
                "tokens_per_s": round(self.tokens_out / self.eval_s, 2) if self.eval_s > 0 else None,
                "num_ctx_first": self.num_ctx[0] if self.num_ctx else None,
                "num_ctx_max": max(self.num_ctx) if self.num_ctx else None,
                "context_grown": self.grown, "compactions": self.compactions, "grow_before_compaction": grow_setting,
                "gpu_share": gpu_share, "checks": checks,
                "extra_calls": sum(entry["calls"] for entry in extra),
                "extra_model_s": round(sum(entry["model_s"] for entry in extra), 2),
                "extra_wall_s": round(sum(entry["wall_s"] for entry in extra), 2),
                "outcome": dict(outcome or {})}


# --------------------------------------------------------------------------- #
# The loop's side: attach, mark, fallback (no-ops when the turn has no observer)
# --------------------------------------------------------------------------- #

def attach(loop: Any) -> TurnCost | None:
    """A new observer on the loop's trace (always on: a few additions per model call)."""
    try:
        cost = TurnCost()
        loop.turn_cost = cost
        loop.trace.add_observer(cost)
        return cost
    except Exception as exc:
        logger.debug("Turn cost not attached: %s", exc)
        return None


def mark(loop: Any, flag_or_check: str) -> None:
    """A check of the loop withdrew the answer and asks again (a loop flag such as '_named_noted' or a name)."""
    cost = getattr(loop, "turn_cost", None)
    if isinstance(cost, TurnCost):
        cost.mark(check_name(flag_or_check), str(getattr(loop, "_reviewed_text", "") or ""))


def fallback(loop: Any, flag_or_check: str) -> None:
    """The check fired again after its rewrite: the code applied its own fix ("" = the check open now)."""
    cost = getattr(loop, "turn_cost", None)
    if isinstance(cost, TurnCost):
        cost.fallback(check_name(flag_or_check) if flag_or_check else "")


async def gpu_share(residency: Any, model_name: str) -> float | None:
    """The loaded model's share in GPU memory from the residency's cached /api/ps (None = unknown)."""
    reader = getattr(residency, "loaded", None)
    if not callable(reader) or not model_name:
        return None
    try:
        loaded = await asyncio.wait_for(reader(), PS_TIMEOUT_S)
    except Exception as exc:                           # noqa: BLE001 -- an unknown share, never a slower turn
        logger.debug("GPU share not read: %s", exc)
        return None
    entry = next((model for model in loaded or [] if getattr(model, "name", "") == model_name), None)
    size = int(getattr(entry, "size", 0) or 0)
    return round(int(getattr(entry, "size_vram", 0) or 0) / size, 3) if size else None


def outcome_of(loop: Any, status: str) -> dict:
    """The turn's own outcome signals (later ones, a regenerate or a thumbs down, are joined by the report)."""
    return {"status": str(status or ""), "coding": bool(getattr(getattr(loop, "_config", None), "coding", False)),
            "tests_ok": getattr(loop, "last_test_ok", None),
            "tests_after_last_edit": bool(getattr(loop, "tests_after_last_edit", False)),
            "stop_reason": str(getattr(loop, "stop_reason", "") or "")}


async def close(turn: Any) -> dict | None:
    """The turn's summary into its run record (part "turn_cost"). Never raises."""
    loop, recorder = getattr(turn, "loop", None), getattr(turn, "recorder", None)
    cost = getattr(loop, "turn_cost", None)
    if not isinstance(cost, TurnCost) or recorder is None:
        return None
    try:
        model = str(getattr(getattr(turn, "model", None), "name", "") or "")
        performance = getattr(getattr(getattr(turn, "services", None), "settings", None), "performance", None)
        grow = getattr(performance, "grow_before_compaction", None)
        status = getattr(loop, "stop_reason", "") or getattr(turn, "run_status", "")
        summary = cost.summary(str(getattr(turn, "final_text", "") or getattr(loop, "_reviewed_text", "") or ""),
                               outcome_of(loop, status), await gpu_share(getattr(turn, "residency", None), model),
                               model, None if grow is None else bool(grow))
        recorder.set_part(PART, summary)
        return summary
    except Exception as exc:
        logger.debug("Turn cost not recorded: %s", exc)
        return None


__all__ = ["PART", "TurnCost", "attach", "check_name", "close", "fallback", "gpu_share", "mark", "outcome_of",
           "overlap"]
