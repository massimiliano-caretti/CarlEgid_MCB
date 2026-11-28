"""
The bounded search of llama-server's CPU options (P3-17): pure logic, no I/O (the mixin persists the state).

Three options of llama-server decide how fast the CPU side of a MoE with experts in RAM runs:
  -t  / --threads        threads of the generation (one token at a time: memory-bound, more threads can be slower)
  -tb / --threads-batch  threads of the prompt reading (compute-bound: often all logical cores help)
  -ub / --ubatch-size    tokens per physical batch of the prompt reading (larger amortises the experts' transfers)
The best values depend on the CPU (hybrid P/E cores, SMT, memory channels) and the build, so they are measured on
this machine instead of guessed. The search is a coordinate descent over a few values per option, one option per
stage, each stage judged on the speed it moves (threads: generation tokens/s; threads-batch and ubatch: prompt
tokens/s of the uncached part). The incumbent starts as llama.cpp's own defaults (every option 0 = not passed).

Bounds: at most len(stages) x a few candidates (7 on a typical machine), each tried for at most MAX_TRIAL_STARTS
natural starts and MAX_EXPLORATION_STARTS in all; then the state is settled and only the incumbent is used.
A candidate replaces the incumbent only when its median beats the incumbent's by GAIN on samples taken with the same
number of expert layers in RAM (the VRAM plan changes it, and it changes the speed far more than the threads do);
a first sample under EARLY_REJECT of the incumbent, or a start that fails, rejects it at once (safe fallback).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from statistics import median

GAIN = 0.05                      # a candidate must be this much faster than the incumbent to replace it
EARLY_REJECT = 0.70              # a first sample this much slower than the incumbent: rejected at once
MIN_SAMPLES = 3                  # samples of one metric at one layer count before a comparison
MAX_SAMPLES = 12                 # samples kept per config (the newest)
MAX_TRIAL_STARTS = 4             # natural starts one candidate may take to gather its samples
MAX_EXPLORATION_STARTS = 24      # starts the whole search may take (incumbent baselines included)
MIN_DECODE_TOKENS = 32           # a generation sample needs at least this many generated tokens
MIN_PREFILL_TOKENS = 256         # a prompt sample needs at least this many uncached prompt tokens
UBATCH_VALUES = (1024, 2048)     # llama.cpp's default -ub is 512; -b defaults to 2048 (ub <= b)

# Stage: (option, metric it moves)
STAGES = (("threads", "decode"), ("threads_batch", "prefill"), ("ubatch", "prefill"))


@dataclass(frozen=True)
class TuneConfig:
    """llama-server's CPU options; 0 = not passed (llama.cpp's default)."""
    threads: int = 0
    threads_batch: int = 0
    ubatch: int = 0

    @property
    def label(self) -> str:
        return f"t{self.threads}-tb{self.threads_batch}-ub{self.ubatch}"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict | None) -> "TuneConfig":
        data = data or {}
        return cls(*(max(0, int(data.get(name) or 0)) for name in ("threads", "threads_batch", "ubatch")))


@dataclass(frozen=True)
class Choice:
    """The options of one start: trial = a candidate under test (its failure falls back to the incumbent)."""
    config: TuneConfig
    trial: bool = False
    key: str | None = None


def candidate_values(option: str, physical: int, logical: int) -> list[int]:
    """The few values tried for one option on this CPU (hardware-agnostic: from its core counts)."""
    physical, logical = max(1, physical), max(1, logical, physical)
    if option == "threads":
        values = [physical, max(1, physical * 3 // 4), max(1, physical // 2)]
    elif option == "threads_batch":
        values = [physical, logical]
    else:
        values = list(UBATCH_VALUES)
    return list(dict.fromkeys(values))


def new_state(physical: int, logical: int, fixed: tuple[str, ...] = ()) -> dict:
    """A fresh search: llama.cpp's defaults as incumbent, the stages of the options the user did not fix."""
    stages = [{"option": option, "metric": metric, "queue": candidate_values(option, physical, logical)}
              for option, metric in STAGES if option not in fixed]
    return {"incumbent": TuneConfig().to_dict(), "stages": stages, "trial": None, "trial_starts": 0,
            "starts": 0, "settled": not stages, "samples": {}, "rejected": {}, "history": []}


# --------------------------------------------------------------------------- #
# Samples
# --------------------------------------------------------------------------- #

def sample_from_timings(timings: dict | None) -> dict:
    """{decode, prefill} in tokens/s from llama-server's timings (a metric is absent when the request was too small)."""
    timings = timings or {}
    out: dict[str, float] = {}

    def rate(count_key: str, ms_key: str, minimum: int) -> float | None:
        count, ms = timings.get(count_key), timings.get(ms_key)
        if isinstance(count, (int, float)) and isinstance(ms, (int, float)) and count >= minimum and ms > 0:
            return float(count) * 1000.0 / float(ms)
        return None

    decode = rate("predicted_n", "predicted_ms", MIN_DECODE_TOKENS)
    prefill = rate("prompt_n", "prompt_ms", MIN_PREFILL_TOKENS)
    if decode is not None:
        out["decode"] = round(decode, 3)
    if prefill is not None:
        out["prefill"] = round(prefill, 3)
    return out


def _values(state: dict, config: TuneConfig, metric: str, layers: int) -> list[float]:
    return [s[metric] for s in state["samples"].get(config.label, [])
            if s.get("layers") == layers and isinstance(s.get(metric), (int, float))]


def _stage(state: dict) -> dict | None:
    return state["stages"][0] if state["stages"] else None


# --------------------------------------------------------------------------- #
# The choice at a natural start
# --------------------------------------------------------------------------- #

def incumbent(state: dict) -> TuneConfig:
    return TuneConfig.from_dict(state.get("incumbent"))


def choose(state: dict, layers: int, idle: bool) -> tuple[TuneConfig, bool]:
    """
    The options of this start and whether they are a trial. Mutates the state (the start is counted). The incumbent
    whenever the search is settled or the CPU is busy; its own baseline first when it lacks samples at `layers`.
    """
    current = incumbent(state)
    if state.get("settled") or not idle:
        return current, False
    if state["starts"] >= MAX_EXPLORATION_STARTS:
        _settle(state, "exploration budget used")
        return current, False
    stage = _stage(state)
    while stage is not None:
        if len(_values(state, current, stage["metric"], layers)) < MIN_SAMPLES:
            state["starts"] += 1
            return current, False                                       # baseline first (no risk)
        trial = TuneConfig.from_dict(state["trial"]) if state.get("trial") else None
        if trial is not None and state["trial_starts"] >= MAX_TRIAL_STARTS:
            _reject(state, trial, "inconclusive")
            trial = None
        if trial is None:
            trial = _next_candidate(state, stage, current)
        if trial is not None:
            state["trial"], state["trial_starts"] = trial.to_dict(), state["trial_starts"] + 1
            state["starts"] += 1
            return trial, True
        state["stages"].pop(0)                                         # stage done: the next option
        stage = _stage(state)
    _settle(state, "search finished")
    return current, False


def _next_candidate(state: dict, stage: dict, current: TuneConfig) -> TuneConfig | None:
    while stage["queue"]:
        value = int(stage["queue"].pop(0))
        candidate = TuneConfig(**{**current.to_dict(), stage["option"]: value})
        if candidate != current and candidate.label not in state["rejected"]:
            state["trial_starts"] = 0
            return candidate
    return None


# --------------------------------------------------------------------------- #
# Recording and deciding
# --------------------------------------------------------------------------- #

def record(state: dict, config: TuneConfig, layers: int, sample: dict) -> str | None:
    """
    Adds one sample of the config at `layers`; returns "adopted" / "rejected" when it decided the running trial,
    else None. Samples of a config that is no longer the trial are still kept (they refine its medians).
    """
    if not sample:
        return None
    rows = state["samples"].setdefault(config.label, [])
    rows.append({"layers": int(layers), **sample})
    del rows[:-MAX_SAMPLES]
    trial = TuneConfig.from_dict(state["trial"]) if state.get("trial") else None
    stage = _stage(state)
    if trial is None or config != trial or stage is None:
        return None
    metric = stage["metric"]
    base = _values(state, incumbent(state), metric, layers)
    mine = _values(state, trial, metric, layers)
    if len(base) < MIN_SAMPLES or not mine:
        return None
    if len(mine) == 1 and mine[0] < median(base) * EARLY_REJECT:
        _reject(state, trial, f"{metric} {mine[0]:.1f} < {EARLY_REJECT:.0%} of {median(base):.1f} tokens/s")
        return "rejected"
    if len(mine) < MIN_SAMPLES:
        return None
    gain = median(mine) / median(base) - 1.0
    if gain >= GAIN:
        state["incumbent"], state["trial"] = trial.to_dict(), None
        _log(state, "adopted", trial, f"{metric} +{gain:.1%} at {layers} layers in RAM")
        return "adopted"
    _reject(state, trial, f"{metric} {gain:+.1%} at {layers} layers in RAM (needs +{GAIN:.0%})")
    return "rejected"


def failed(state: dict, config: TuneConfig, reason: str) -> None:
    """A trial that could not start (memory of a larger ubatch, an option refused): never tried again."""
    _reject(state, config, f"start failed: {reason}"[:200])


def _reject(state: dict, config: TuneConfig, reason: str) -> None:
    state["rejected"][config.label] = reason
    if state.get("trial") and TuneConfig.from_dict(state["trial"]) == config:
        state["trial"], state["trial_starts"] = None, 0
    _log(state, "rejected", config, reason)


def _settle(state: dict, reason: str) -> None:
    state["settled"], state["trial"] = True, None
    _log(state, "settled", incumbent(state), reason)


def _log(state: dict, event: str, config: TuneConfig, reason: str) -> None:
    state["history"] = (state.get("history") or [])[-19:] + [{"event": event, "config": config.label, "why": reason}]
