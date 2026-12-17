"""
Where one turn's time went, phase by phase (C4 of docs/research/2026-12-07-colibri-compared.md): the summary kept
with the turn trace (a {"type": "phases", ...} record, engine/agents/runs/turn_trace.py), the run record (part
"phases") and shown as a stacked bar on the Run page (interface/js/components/turn_phases_bar.js).

CarlEgid cannot see inside the model, so the phases are the ones it can tell apart from outside:

  waiting_s       waiting for the GPU, for admission, for the model to load (the turn's activity ledger,
                  engine/agents/runs/phase_ledger.py); None (unknown) without a ledger: a sub-agent's loop, an old file
  prefill_s       the backend reading the prompt: Ollama's prompt_eval_duration, llama-server's timings.prompt_ms (put
                  in the same field by engine/llm/backends/llamacpp/openai_bridge.py)
  decode_s        the backend writing: eval_duration / timings.predicted_ms
  model_unsplit_s model calls whose backend reported no prefill / decode split (a remote API, a call that failed):
                  their whole wall time, never divided by a guess
  tools_s         tool execution (and `by_tool`: per tool, calls and seconds)
  slow_model_s    the part of prefill_s + decode_s + model_unsplit_s the chat turn's time budget did not count: the
                  model's time beyond the reference speeds (engine/llm/residency/model_waits.py slow()); inside the
                  model phases, not a phase of its own. None without the chat turn's meter
  permission_s    waiting for the user's approval (human time, from the ledger; None without one)
  overhead_s      the rest of the turn: CarlEgid's own work (context building, retrieval, checks between steps,
                  transport); None when the turn's total time is unknown

prefill_s / decode_s are None when no call of the turn reported the split (unknown, not zero); unsplit_calls says
how many calls are in model_unsplit_s. Nothing is measured here: PhaseTotals adds up, call by call, numbers the trace
already receives (a few additions per call, no I/O).
"""

from __future__ import annotations

import time
from typing import Any, Iterable

from engine.agents.runs.phase_ledger import category_of

NS = 1e9
MAX_TOOLS = 12                 # tools listed by name (the slowest); their total is always complete
DONE_PHASE = "done"            # the ledger's phase after the end of the turn: not part of it


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


class PhaseTotals:
    """The sums of one turn's model and tool calls (one per TurnTrace)."""

    __slots__ = ("calls", "split_calls", "prefill_ns", "decode_ns", "prompt_tokens", "new_tokens", "new_known",
                 "decoded_tokens", "split_read_tokens", "split_decoded_tokens", "unsplit_s", "tools_s", "tools")

    def __init__(self) -> None:
        self.calls = self.split_calls = 0
        self.prefill_ns = self.decode_ns = 0.0
        self.prompt_tokens = self.new_tokens = self.decoded_tokens = 0
        self.new_known = False
        self.split_read_tokens = self.split_decoded_tokens = 0
        self.unsplit_s = self.tools_s = 0.0
        self.tools: dict[str, list] = {}           # name -> [calls, seconds]

    def add_call(self, prompt_tokens: Any, eval_tokens: Any, durations: dict | None, wall_s: Any,
                 new_tokens: Any = None) -> None:
        """One model call: its token counts, the backend's durations (ns, Ollama's names), its wall time."""
        self.calls += 1
        prompt, produced = int(_number(prompt_tokens) or 0), int(_number(eval_tokens) or 0)
        new = _number(new_tokens)
        self.prompt_tokens += prompt
        self.decoded_tokens += produced
        if new is not None:
            self.new_tokens += int(new)
            self.new_known = True
        durations = durations or {}
        prefill, decode = _number(durations.get("prompt_eval_duration")), _number(durations.get("eval_duration"))
        if prefill is None or decode is None:      # the backend did not say: the whole call stays unsplit
            self.unsplit_s += max(0.0, _number(wall_s) or 0.0)
            return
        self.split_calls += 1
        self.prefill_ns += max(0.0, prefill)
        self.decode_ns += max(0.0, decode)
        self.split_read_tokens += int(new) if new is not None else prompt
        self.split_decoded_tokens += produced

    def add_tool(self, name: Any, duration_s: Any) -> None:
        seconds = max(0.0, _number(duration_s) or 0.0)
        entry = self.tools.setdefault(str(name or "tool"), [0, 0.0])
        entry[0] += 1
        entry[1] += seconds
        self.tools_s += seconds

    def summary(self, total_s: float | None = None, waiting_s: float | None = None,
                permission_s: float | None = None, slow_model_s: float | None = None) -> dict:
        """The phases of the turn (module docstring); total_s / waiting_s / permission_s from the ledger, if any,
        slow_model_s from the chat turn's meter."""
        prefill = self.prefill_ns / NS if self.split_calls else None
        decode = self.decode_ns / NS if self.split_calls else None
        parts = [waiting_s, prefill, decode, self.unsplit_s, self.tools_s, permission_s]
        known = sum(part for part in parts if part is not None)
        overhead = max(0.0, total_s - known) if total_s is not None else None
        tools = sorted(self.tools.items(), key=lambda item: item[1][1], reverse=True)[:MAX_TOOLS]
        return {
            "total_s": _round(total_s), "waiting_s": _round(waiting_s), "prefill_s": _round(prefill),
            "decode_s": _round(decode), "model_unsplit_s": round(self.unsplit_s, 2), "tools_s": round(self.tools_s, 2),
            "slow_model_s": _round(slow_model_s),
            "permission_s": _round(permission_s), "overhead_s": _round(overhead),
            "prompt_tokens": self.prompt_tokens, "prompt_new_tokens": self.new_tokens if self.new_known else None,
            "decoded_tokens": self.decoded_tokens,
            "prefill_tokens_per_s": _rate(self.split_read_tokens, prefill),
            "decode_tokens_per_s": _rate(self.split_decoded_tokens, decode),
            "model_calls": self.calls, "unsplit_calls": self.calls - self.split_calls,
            "by_tool": [{"name": name, "calls": calls, "seconds": round(seconds, 2)} for name, (calls, seconds) in tools],
        }


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 2)


def _rate(tokens: int, seconds: float | None) -> float | None:
    return round(tokens / seconds, 1) if seconds and seconds > 0 and tokens > 0 else None


def ledger_times(tracker: Any) -> dict:
    """total_s / waiting_s / permission_s of the turn from its activity tracker's ledger ({} without one)."""
    ledger = getattr(tracker, "ledger", None)
    if ledger is None:
        return {}
    clock = getattr(tracker, "_clock", None) or time.monotonic
    try:
        raw = ledger.raw(clock())
    except Exception:                                   # a measurement never breaks a turn
        return {}
    totals = {"total_s": 0.0, "waiting_s": 0.0, "permission_s": 0.0}
    for phase, seconds in raw.items():
        if phase == DONE_PHASE:
            continue
        totals["total_s"] += seconds
        category = category_of(phase)
        if category == "waiting_loading":
            totals["waiting_s"] += seconds
        elif category == "permission":
            totals["permission_s"] += seconds
    return totals


def of_records(records: Iterable[dict]) -> dict | None:
    """
    The phases of a trace file: its last "phases" record, or (older files) the sums of its call and tool records
    with the waiting, the permission and the total unknown. None when the file has no call and no tool.
    """
    totals, last, seen = PhaseTotals(), None, False
    for record in records:
        kind = record.get("type")
        if kind == "phases":
            last = record
        elif kind == "call":
            seen = True
            totals.add_call(record.get("prompt_eval_count"), record.get("eval_count"), record.get("durations_ns"),
                            record.get("wall_s"), record.get("prefill_new_tokens"))
        elif kind == "tool":
            seen = True
            totals.add_tool(record.get("name"), record.get("duration_s"))
    if last is not None:
        return {key: value for key, value in last.items() if key not in ("type", "time")}
    return totals.summary() if seen else None


def of_timeline(events: Iterable[dict]) -> dict | None:
    """
    The phases of a run's timeline events (engine/agents/runs/task_store/ model_call / tool events): the backend's
    split is not in them, so the model time is all unsplit. None without a model or tool event.
    """
    totals, seen = PhaseTotals(), False
    for event in events:
        if event.get("kind") == "model_call":
            seen = True
            totals.add_call(event.get("prompt_tokens"), event.get("eval_tokens"), None, event.get("duration_s"))
        elif event.get("kind") == "tool":
            seen = True
            totals.add_tool(event.get("name"), event.get("duration_s"))
    return totals.summary() if seen else None


__all__ = ["PhaseTotals", "ledger_times", "of_records", "of_timeline"]
