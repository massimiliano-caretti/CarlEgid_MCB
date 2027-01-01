"""
The total time of a turn on each engine, and the choice between them (RT-6, engines.total_time_selector; pure: no
I/O, no import of the engines' code). total_time_select.py gathers the inputs and calls estimate() and decide().

The old rule (proposals.AutoTable) compares generation speeds: an engine at least 15% faster at decoding, an answer
of 400 tokens assumed, the switch amortised over 3 turns, the prompt size unknown. The owner's runtime study
(2026-12-18, Qwen3.5 9B) showed why that is not enough: for 50-100 written tokens the Ollama already holding the model
answers first, from about 400 tokens llama.cpp answers first even when it must load. So, per candidate engine:

  T(this turn) = queue + release + load + init + first token + prompt reading + generation
  T(next turn) = first token + reading the new part of the prompt + generation           (the engine warm, its
                                                                                          prompt cache holding the chat)
  per turn     = (T(this turn) + (k - 1) T(next turn)) / k + likely restarts + penalty

  queue        the requests the engine (or the engine to release) is answering now x their usual length
  release      the engine holding the GPU gives it back (RELEASE_S: assumed until RT-10 measures them)
  load         the calibration's cold load (RT-4: its median; the server's start plus the first answer), 0 when the
               engine already holds the weights
  init         inside the calibration's load (a server's start is part of it); kept apart for RT-5's diagnosis
  first token  the calibration's warm time to the first token (a cold engine's is inside its load)
  prompt       the prompt tokens the engine must read / its warm prompt speed: the new part only on the engine that
               served the chat's last turn and still holds it (its prefix cache), the whole prompt elsewhere
  generation   (output tokens - 1) / its warm decode speed, plus one first token for every other model call of the turn
               (a tool loop calls the model several times); a speed observed far below the calibration's replaces it
  restarts     the probability that the engine fails now (its recent crashes, timeouts, out-of-memory, fallbacks)
               x what a failure costs (a cold load and the turn again)
  penalty      a temporary cost for an engine that failed repeatedly, decaying (engine_health.py)
  k            the turns the chat is expected to stay on this model (next-turn prediction, turn_workload.py): 1 on a
               new chat, up to AMORTISE_TURNS once it has history, so a load is amortised only when it will be reused

decide() then keeps the engine with the least time per turn, except that (no ping-pong):
  - the engine holding the weights now (the incumbent) is left only for a gain of at least HYSTERESIS of its time
    and MIN_GAIN_S seconds (AGENT_HYSTERESIS for an agent's turn when the incumbent reads the same weights: agents
    keep to the resident model when quality allows);
  - an engine the selector switched to less than MIN_RESIDENCY_S ago is not left at all, unless it is failing
    (UNHEALTHY) or cannot serve the turn;
  - equal times keep today's engine.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from engine.llm.engines import COLIBRI, LLAMACPP, OLLAMA, STRATA, VLLM

HYSTERESIS = 0.10                      # leave the incumbent only for this share of its time ...
MIN_GAIN_S = 0.5                       # ... and at least these seconds per turn
AGENT_HYSTERESIS = 0.25                # an agent's turn keeps to the resident model (same weights) more firmly
MIN_RESIDENCY_S = 120.0                # an engine switched to is kept this long at least
UNHEALTHY = 0.5                        # the incumbent's failure probability from which it is left at once
AMORTISE_TURNS = 3                     # the most turns a load is amortised over (proposals.AMORTISE_TURNS)
RELEASE_S = {OLLAMA: 1.0, LLAMACPP: 1.0, COLIBRI: 3.0, VLLM: 5.0, STRATA: 2.0}   # assumed (RT-10 measures them)
CHAT, CODING, REASONING, RAG, TOOLS, AGENTS = "chat", "coding", "reasoning", "rag", "tools", "agents"
KINDS = (CHAT, CODING, REASONING, RAG, TOOLS, AGENTS)


@dataclass
class Workload:
    """What the turn asks of an engine (turn_workload.py builds it in the chat path)."""
    task: str = CHAT                   # one of KINDS
    conversation: str = ""
    prompt_tokens: int = 0             # system + history + tools + documents + message (estimate)
    fresh_tokens: int = 0              # the part an engine holding the chat's prefix must still read
    output_tokens: int = 400           # expected written tokens of the whole turn (every model call)
    calls: int = 1                     # expected model calls of the turn
    turns: int = 1                     # k: the turns the chat is expected to stay on this model
    needs: tuple[str, ...] = ()        # capabilities the turn needs: tools, vision, thinking, structured
    sources: dict[str, str] = field(default_factory=dict)   # where each figure comes from (the trace says so)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Speeds:
    """An engine's calibration (RT-4) for these weights: warm medians, the cold load's median and p95."""
    ttft_s: float
    decode_tps: float
    prompt_tps: float = 0.0
    load_s: float = 0.0
    load_p95_s: float = 0.0


@dataclass
class State:
    """Where the engine stands now (RT-2's coordinator, the lifecycle, the selector's memory)."""
    warm: bool = False                 # it holds these weights loaded now
    prefix: bool = False               # ... and served the chat's last turn (its prompt cache holds the chat)
    release: dict[str, float] = field(default_factory=dict)   # engine to give the GPU back -> seconds
    queue_s: float = 0.0
    blocked: str = ""                  # why it cannot be used now (another running turn holds the GPU)


@dataclass
class Health:
    """The engine's recent behaviour (engine_health.py)."""
    p_fail: float = 0.0
    penalty_s: float = 0.0
    decode_tps: float = 0.0            # a speed observed far below the calibration's (0 = none)
    failures: float = 0.0
    note: str = ""


@dataclass
class Estimate:
    engine: str
    queue_s: float = 0.0
    release_s: float = 0.0
    load_s: float = 0.0
    init_s: float = 0.0
    first_s: float = 0.0
    prompt_s: float = 0.0
    generation_s: float = 0.0
    restarts_s: float = 0.0
    penalty_s: float = 0.0
    this_turn_s: float = 0.0
    next_turn_s: float = 0.0
    per_turn_s: float = 0.0
    warm: bool = False
    p_fail: float = 0.0
    excluded: str = ""                 # why it is not a candidate ("" = it is)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        found = {key: (round(value, 3) if isinstance(value, float) else value) for key, value in asdict(self).items()}
        return {key: value for key, value in found.items() if value not in ("", [], None)}


def excluded(engine: str, reason: str) -> Estimate:
    return Estimate(engine=engine, excluded=reason)


def estimate(engine: str, speeds: Speeds, work: Workload, state: State, health: Health | None = None) -> Estimate:
    """The time of `work` on `engine` (module docstring)."""
    health = health or Health()
    if state.blocked:
        return excluded(engine, state.blocked)
    if speeds.decode_tps <= 0 or speeds.ttft_s <= 0:
        return excluded(engine, "no valid measure")
    found = Estimate(engine=engine, warm=state.warm, p_fail=round(health.p_fail, 3))
    decode = speeds.decode_tps
    if 0 < health.decode_tps < decode:
        decode = health.decode_tps
        found.notes.append(f"observed {health.decode_tps:.1f} tok/s, calibrated {speeds.decode_tps:.1f}")
    reading = speeds.prompt_tps
    if reading <= 0:
        found.notes.append("prompt speed not measured: prompt reading not counted")

    def read(tokens: int) -> float:
        return tokens / reading if reading > 0 and tokens > 0 else 0.0

    found.queue_s = max(0.0, state.queue_s)
    calls = max(1, work.calls)
    writing = max(0, work.output_tokens - 1) / decode + (calls - 1) * speeds.ttft_s
    if state.warm:
        found.first_s = speeds.ttft_s
        found.prompt_s = read(work.fresh_tokens if state.prefix else work.prompt_tokens)
    else:
        found.release_s = sum(state.release.values())
        found.load_s = max(0.0, speeds.load_s)
        found.prompt_s = read(work.prompt_tokens)
        if speeds.load_s <= 0:
            found.notes.append("cold load not measured")
    found.generation_s = writing
    found.this_turn_s = (found.queue_s + found.release_s + found.load_s + found.init_s + found.first_s
                         + found.prompt_s + found.generation_s)
    found.next_turn_s = speeds.ttft_s + read(work.fresh_tokens) + writing
    found.restarts_s = health.p_fail * (max(0.0, speeds.load_s) + speeds.ttft_s + read(work.prompt_tokens) + writing)
    found.penalty_s = max(0.0, health.penalty_s)
    if health.note:
        found.notes.append(health.note)
    turns = max(1, work.turns)
    found.per_turn_s = ((found.this_turn_s + (turns - 1) * found.next_turn_s) / turns + found.restarts_s
                        + found.penalty_s)
    return found


@dataclass
class Verdict:
    engine: str
    reason: str
    incumbent: str = ""
    margin: float = 0.0


def decide(estimates: list[Estimate], *, today: str, incumbent: str = "", task: str = CHAT,
           incumbent_age_s: float | None = None, same_weights: bool = True) -> Verdict:
    """The engine of the turn among `estimates` (module docstring). `incumbent`: the engine holding the weights now
    ("" = none); `incumbent_age_s`: since the selector switched to it (None = it did not)."""
    usable = [found for found in estimates if not found.excluded]
    if not usable:
        return Verdict(today, "no engine can serve the turn: today's", incumbent)
    best = min(usable, key=lambda found: (round(found.per_turn_s, 6), found.engine != today))
    held = next((found for found in usable if found.engine == incumbent), None)
    if held is None:
        return Verdict(best.engine, "least total time", incumbent)
    if best is held:
        return Verdict(held.engine, "least total time (the engine holding the model)", incumbent)
    if held.p_fail >= UNHEALTHY:
        return Verdict(best.engine, f"the engine holding the model fails (p={held.p_fail:.2f})", incumbent)
    if incumbent_age_s is not None and incumbent_age_s < MIN_RESIDENCY_S:
        return Verdict(held.engine, f"minimum residency ({incumbent_age_s:.0f} s of {MIN_RESIDENCY_S:.0f} s)",
                       incumbent)
    margin = AGENT_HYSTERESIS if task == AGENTS and same_weights else HYSTERESIS
    gain = held.per_turn_s - best.per_turn_s
    if gain < MIN_GAIN_S or best.per_turn_s > held.per_turn_s * (1 - margin):
        return Verdict(held.engine, f"within the hysteresis ({gain:.2f} s, {margin:.0%} needed)", incumbent, margin)
    return Verdict(best.engine, f"least total time, {gain:.2f} s per turn less", incumbent, margin)


__all__ = ["AGENTS", "AGENT_HYSTERESIS", "AMORTISE_TURNS", "CHAT", "CODING", "Estimate", "HYSTERESIS", "Health",
           "KINDS", "MIN_GAIN_S", "MIN_RESIDENCY_S", "RAG", "REASONING", "RELEASE_S", "Speeds", "State", "TOOLS",
           "UNHEALTHY", "Verdict", "Workload", "decide", "estimate", "excluded"]
