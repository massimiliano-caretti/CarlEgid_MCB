"""
What the engine calibration concludes (block E2): when another engine is clearly faster for the SAME weights, a
proposal for the owner; once he accepts it, "auto" may use that engine, turn by turn, when the switch pays.

Clearly faster (faster()):
  - decode at least DECODE_MARGIN faster (15%),
  - the first token not later than today's beyond TTFT_TOLERANCE (5%, the noise of a short prompt) + TTFT_SLACK_S,
  - the prompt read not slower beyond PROMPT_TOLERANCE (10%) when both are known,
  - the switch counted: the extra seconds of its cold start (load_s) are won back within BREAK_EVEN_TURNS turns of
    TURN_TOKENS written tokens;
  - both measured by the same method (calibration_probe.METHOD): the medians of the warm requests for the steady state
    (ttft_s, decode_tps, prompt_tps), the median of the cold loads for the switch (load_s).

Never a silent change: a proposal is only a record ("this is faster: use it?"); nothing changes until the owner
accepts it (the preference written through preferences.py), and AutoTable, installed in routing.set_calibration,
answers only with an engine of an ACCEPTED proposal that the latest measures still find faster (never a regression),
and only when this turn's switch pays (the engine holding the GPU now, the cold start of the other). A model of no
accepted proposal is not covered: its "auto" turns read nothing at all (routing.covers).

A twin (another file of the model the owner declared, calibration.py) is proposed like any engine; its proposal
carries "twin" (file, quantisation, draft, text only) for the page to say so. A Strata pack the owner declared
(another quantisation) carries "pack" (file, note): the page says that its answers differ, so the owner never takes a
change of quality for a change of speed. AutoTable uses an engine only when its
measure is of the name accepted and of the name this turn would be served as (a twin added or taken away since).

With engines.total_time_selector on (RT-6) the rule above no longer decides: AutoTable.measures() hands today's and the
accepted engines' measures to total_time_select.py, which compares the turn's total time on each (total_time.py). The
owner's acceptance still decides which engines "auto" may use at all.
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from typing import Any

from engine.llm.engines.calibration_store import ACCEPTED, OPEN, Result

DECODE_MARGIN = 0.15
TTFT_TOLERANCE = 0.05
TTFT_SLACK_S = 0.05
PROMPT_TOLERANCE = 0.10
TURN_TOKENS = 400                    # the tokens an average answer writes (the gain of one turn)
BREAK_EVEN_TURNS = 5                 # a cold start slower than today's must be won back within this many turns
AMORTISE_TURNS = 3                   # a turn's switch: paid back within this many turns on the engine switched to


@dataclass
class Gain:
    decode_pct: float                # how much faster it writes (%)
    ttft_delta_s: float              # first token: its seconds minus today's (negative = sooner)
    prompt_pct: float | None         # how much faster it reads the prompt (%), None = not known
    turn_gain_s: float               # seconds saved by one turn of TURN_TOKENS
    extra_load_s: float              # its cold start minus today's (the switch), >= 0
    break_even_turns: float          # turns to win the switch back (0 = no extra cost)

    def to_dict(self) -> dict[str, Any]:
        return {key: (round(value, 3) if isinstance(value, float) else value) for key, value in self.__dict__.items()}


def turn_seconds(result: Result, tokens: int = TURN_TOKENS, prompt_tokens: int = 0) -> float:
    """The seconds of one turn on this engine: first token, the answer, the part of the prompt beyond the short one."""
    reading = prompt_tokens / result.prompt_tps if prompt_tokens and result.prompt_tps > 0 else 0.0
    return result.ttft_s + reading + max(0, tokens - 1) / result.decode_tps


def gain(today: Result, other: Result, prompt_tokens: int = 0) -> Gain:
    turn_gain = turn_seconds(today, prompt_tokens=prompt_tokens) - turn_seconds(other, prompt_tokens=prompt_tokens)
    extra = max(0.0, other.load_s - today.load_s)
    prompt = (other.prompt_tps / today.prompt_tps - 1) * 100 if today.prompt_tps > 0 and other.prompt_tps > 0 else None
    turns = 0.0 if extra <= 0 else (extra / turn_gain if turn_gain > 0 else float("inf"))
    return Gain(decode_pct=(other.decode_tps / today.decode_tps - 1) * 100, ttft_delta_s=other.ttft_s - today.ttft_s,
                prompt_pct=prompt, turn_gain_s=turn_gain, extra_load_s=extra, break_even_turns=turns)


def faster(today: Result | None, other: Result | None) -> Gain | None:
    """The gain of `other` over `today` when it is clearly faster (module docstring), else None."""
    if today is None or other is None or not today.ok or not other.ok or today.method != other.method:
        return None                              # two measures of different methods (RT-4) are never compared
    found = gain(today, other)
    if other.decode_tps < today.decode_tps * (1 + DECODE_MARGIN):
        return None
    if other.ttft_s > today.ttft_s * (1 + TTFT_TOLERANCE) + TTFT_SLACK_S:
        return None
    if found.prompt_pct is not None and found.prompt_pct < -PROMPT_TOLERANCE * 100:
        return None
    if found.turn_gain_s <= 0 or found.break_even_turns > BREAK_EVEN_TURNS:
        return None
    return found


def proposal_id(key: str, model: str, engine: str, today: str, builds: tuple[str, str]) -> str:
    """The same weights, model, engines and builds: the same proposal (a dismissed one is not made again until an
    engine's build changes)."""
    text = "|".join((key, model, engine, today, *builds))
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def best_proposal(key: str, group: dict[str, Any], results: dict[str, Result]) -> dict[str, Any] | None:
    """The proposal for a measured group: the clearly faster engine with the largest turn gain (None = keep today)."""
    today, model = str(group.get("today") or ""), str(group.get("model") or "")
    members = group.get("members") or {}
    best: tuple[float, str, Gain] | None = None
    for engine in members:
        if engine == today:
            continue
        found = faster(results.get(today), results.get(engine))
        if found is not None and (best is None or found.turn_gain_s > best[0]):
            best = (found.turn_gain_s, engine, found)
    if best is None:
        return None
    _, engine, found = best
    builds = (results[engine].build, results[today].build)
    proposal = {"id": proposal_id(key, model, engine, today, builds), "group": key, "model": model, "engine": engine,
                "target": str(members.get(engine) or ""), "today": today, "status": OPEN, "created_at": time.time(),
                "gain": found.to_dict(), "measured": {engine: _brief(results[engine]), today: _brief(results[today])}}
    for name in ("twin", "pack"):                 # another file of the model (a twin, a Strata pack): said so
        other = group.get(name) or {}
        if other.get("engine") == engine and other.get("target") == proposal["target"]:
            proposal[name] = {k: v for k, v in other.items() if k != "path"}
    return proposal


def _brief(result: Result) -> dict[str, Any]:
    return {"ttft_s": round(result.ttft_s, 3), "decode_tps": round(result.decode_tps, 2),
            "prompt_tps": round(result.prompt_tps, 1), "load_s": round(result.load_s, 2),
            "measured_at": result.measured_at, "build": result.build, "method": result.method}


# ---------------------------------------------------------------------------------------------- the table of "auto"
class AutoTable:
    """routing.set_calibration's table: for an "auto" turn, an ACCEPTED engine that is still faster and whose switch
    pays now; None = today's choice."""

    def __init__(self, groups: dict[str, dict], results: dict[str, dict[str, Result]], proposals: dict[str, dict]):
        self._accepted: dict[str, dict[str, str]] = {}          # group -> engine -> the name accepted ("" = any)
        for proposal in proposals.values():
            if proposal.get("status") == ACCEPTED:
                self._accepted.setdefault(str(proposal.get("group")), {})[str(proposal.get("engine"))] = \
                    str(proposal.get("target") or "")
        self._results = {key: results.get(key) or {} for key in self._accepted}
        self._groups = {key: groups.get(key) or {} for key in self._accepted}
        self._by_model: dict[str, list[str]] = {}               # a model may have a group with a twin and one without
        for key in self._accepted:
            group = groups.get(key) or {}
            for name in dict.fromkeys([group.get("model"), *(group.get("members") or {}).values()]):
                if name:
                    self._by_model.setdefault(str(name), []).append(key)

    def __bool__(self) -> bool:
        return bool(self._by_model)

    def covers(self, model: str) -> bool:
        return model in self._by_model

    def __call__(self, context: Any) -> str | None:
        best: tuple[float, str] | None = None
        for key in self._by_model.get(context.model) or []:
            results, today = self._results[key], self._results[key].get(context.today)
            for engine in context.options:
                if engine == context.today or engine not in self._accepted[key]:
                    continue
                other = results.get(engine)
                if not _serves(context, engine, other, self._accepted[key][engine]):
                    continue                                    # measured as another file than this turn would read
                if faster(today, other) is None:                # the latest measures no longer find it faster
                    continue
                turn_gain = gain(today, other, context.prompt_tokens).turn_gain_s
                if turn_gain * AMORTISE_TURNS <= switch_cost(context, engine, today, other):
                    continue
                if best is None or turn_gain > best[0]:
                    best = (turn_gain, engine)
        return best[1] if best else None

    def measures(self, context: Any) -> dict[str, Result]:
        """RT-6 (total_time_select.py): today's engine and every ACCEPTED engine of context.options with a valid
        measure of the name this turn would be served as, by the same method as today's ({} = nothing to compare)."""
        found: dict[str, Result] = {}
        for key in self._by_model.get(context.model) or []:
            results = self._results[key]
            today = results.get(context.today)
            if today is None or not today.ok:
                continue
            found.setdefault(context.today, today)
            for engine in context.options:
                other = results.get(engine)
                if engine == context.today or engine not in self._accepted[key] or other is None or not other.ok \
                        or other.method != today.method or not _serves(context, engine, other,
                                                                       self._accepted[key][engine]):
                    continue
                found.setdefault(engine, other)
        return found if len(found) > 1 else {}

    def other_file(self, model: str, engine: str) -> bool:
        """`engine` serves `model` with another file of it (a twin, a Strata pack: another quality)."""
        return any(str((group.get(name) or {}).get("engine") or "") == engine
                   for group in (self._groups.get(key) or {} for key in self._by_model.get(model) or [])
                   for name in ("twin", "pack"))


def _serves(context: Any, engine: str, measured: Result | None, accepted: str) -> bool:
    """The engine's measure is of the name the owner accepted and of the name this turn would be served as
    (context.targets; a twin added or taken away since changes it)."""
    if measured is None or (accepted and measured.target != accepted):
        return False
    targets = getattr(context, "targets", None) or {}
    return not targets or targets.get(engine) == measured.target


def switch_cost(context: Any, engine: str, today: Result, other: Result) -> float:
    """Seconds this turn pays to answer on `engine` rather than today's: the context's own figure when it has one;
    else nothing when it holds the GPU already, its cold start when another engine holds it, and the difference of
    the two cold starts when none does (today's would load too)."""
    given = (getattr(context, "switch_cost_s", None) or {}).get(engine)
    if given is not None:
        return max(0.0, float(given))
    loaded = getattr(context, "loaded_engine", "")
    if loaded == engine:
        return 0.0
    if loaded:
        return other.load_s
    return max(0.0, other.load_s - today.load_s)


__all__ = ["AMORTISE_TURNS", "AutoTable", "BREAK_EVEN_TURNS", "DECODE_MARGIN", "Gain", "best_proposal", "faster",
           "gain", "proposal_id", "switch_cost", "turn_seconds"]
