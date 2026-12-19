"""
RT-9 (engines.param_autocalibration, off by default): the bounded search of llama-server's options. Pure: no I/O
(param_tuner.py keeps the states, calibration_params.py measures).

The search space is small and fixed (space()): a few values of each option, from this computer's cores, this build's
--help and the GPU count, never anything the build does not list:
  threads        -t   generation threads             physical cores, 3/4 of them, half of them     moves decode
  threads_batch  -tb  prompt threads                 physical, logical cores                       moves prefill
  ubatch         -ub  physical batch                 1024, 2048 (llama.cpp's default 512)          moves prefill
  batch          -b   logical batch                  1024, 4096 (default 2048; never below -ub)    moves prefill
  flash_attn     -fa  flash attention                off when today's is on, on when off           moves both
  cache_type     -ctk/-ctv the KV cache type         f16, q8_0, q4_0 but today's                   moves both
  split          the expert layers in RAM            one fewer, one more than CarlEgid's plan      moves decode
                 (a MoE whose experts do not all fit)
  split_mode     -sm  the split over the cards       row (two or more GPUs)                        moves decode
An option the owner set by hand (llamacpp.extra_args, llamacpp.threads) is left out by the caller.

One change at a time: every trial is the last good set with ONE option changed (a coordinate search in the order
above). A trial is kept only when it is measurably better and nothing regressed:
  - it ran: its start, every request, no out-of-memory, the options it asked for (a failure rejects it at once);
  - its answers are as good: the quality checks it passed are no fewer than the last good set's (temperature 0);
  - the speed its option moves is at least GAIN faster, and the other speed at most SLOWER_OK slower.
Bounds: MAX_TRIALS trials per state (each option's values once); then the state is settled and only its last good set
is used. Rollback (rollback()) puts today's options back as the last good set (a failure of a start with them, another
build, other weights or another GPU: the caller keys the states by them).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields, replace

GAIN = 0.05
SLOWER_OK = 0.03
MAX_TRIALS = 16
CACHE_TYPES = ("f16", "q8_0", "q4_0")
ORDER = ("threads", "threads_batch", "ubatch", "batch", "flash_attn", "cache_type", "split", "split_mode")
METRIC = {"threads": "decode", "threads_batch": "prefill", "ubatch": "prefill", "batch": "prefill",
          "flash_attn": "both", "cache_type": "both", "split": "decode", "split_mode": "decode"}


@dataclass(frozen=True)
class Params:
    """llama-server's options of a start; each empty value = today's (not passed, or CarlEgid's own choice)."""
    threads: int = 0
    threads_batch: int = 0
    ubatch: int = 0
    batch: int = 0
    flash_attn: str = ""             # "on" | "off"
    cache_type: str = ""             # f16 | q8_0 | q4_0
    split: int = 0                   # expert layers in RAM added to CarlEgid's plan (-1: one fewer)
    split_mode: str = ""             # layer | row

    @property
    def label(self) -> str:
        changed = [f"{name}={value}" for name, value in asdict(self).items() if value not in (0, "")]
        return ",".join(changed) or "today"

    def to_dict(self) -> dict:
        return {name: value for name, value in asdict(self).items() if value not in (0, "")}

    @classmethod
    def from_dict(cls, data: dict | None) -> "Params":
        data, found = data or {}, {}
        for item in fields(cls):
            value = data.get(item.name)
            if value in (None, "", 0):
                continue
            found[item.name] = int(value) if item.type in ("int", int) else str(value)
        return cls(**found)


def space(physical: int, logical: int, features, *, gpus: int = 1, moe_in_ram: bool = False,
          cache_today: str = "q8_0", flash_today: bool = True, fixed: tuple[str, ...] = ()) -> list[list]:
    """[[option, [values]]] in ORDER: the few values tried on this computer and build (module docstring)."""
    physical, logical = max(1, int(physical)), max(1, int(logical), int(physical))
    values = {
        "threads": [physical, max(1, physical * 3 // 4), max(1, physical // 2)] if features.has("--threads") else [],
        "threads_batch": [physical, logical] if features.has("--threads-batch") else [],
        "ubatch": [1024, 2048] if features.has("--ubatch-size") else [],
        "batch": [1024, 4096] if features.has("--batch-size") else [],
        "flash_attn": (["off" if flash_today else "on"] if features.has("--flash-attn")
                       and features.flash_attn_takes_value else []),
        "cache_type": [kind for kind in CACHE_TYPES if kind != (cache_today or "f16").lower()]
        if features.has("--cache-type-k") else [],
        "split": [-1, 1] if moe_in_ram else [],
        "split_mode": ["row"] if gpus >= 2 and features.has("--split-mode") else [],
    }
    return [[option, list(dict.fromkeys(values[option]))] for option in ORDER
            if values[option] and option not in fixed]


def new_state(found: list[list]) -> dict:
    return {"space": [[option, list(values)] for option, values in found], "good": {}, "good_metrics": {},
            "trial": None, "trials": 0, "settled": not found, "tried": {}, "history": []}


def good(state: dict) -> Params:
    return Params.from_dict(state.get("good"))


def next_trial(state: dict) -> Params | None:
    """The next trial (the last good set with one option changed), None when the search is settled."""
    if state.get("settled"):
        return None
    if int(state.get("trials") or 0) >= MAX_TRIALS:
        _settle(state, "trial budget used")
        return None
    current = good(state)
    while state["space"]:
        option, queue = state["space"][0]
        while queue:
            value = queue.pop(0)
            trial = replace(current, **{option: value})
            if trial == current or trial.label in state["tried"]:
                continue
            if option == "ubatch" and int(current.batch or 2048) < int(value):
                continue                                 # -ub never above -b
            if option == "batch" and int(value) < int(current.ubatch or 512):
                continue
            state["trial"], state["trials"] = trial.to_dict(), int(state.get("trials") or 0) + 1
            return trial
        state["space"].pop(0)
    _settle(state, "search finished")
    return None


def _changed(state: dict, trial: Params) -> str:
    current = good(state)
    return next((name for name in ORDER if getattr(trial, name) != getattr(current, name)), "")


def judge(state: dict, trial: Params, metrics: dict, baseline: dict) -> str:
    """
    "adopted" / "rejected" for a measured trial against the last good set's `baseline` (module docstring). metrics:
    {ok, decode_tps, prefill_tps, quality, error}. Mutates the state.
    """
    state["trial"] = None
    option = _changed(state, trial)
    if not metrics.get("ok"):
        return _reject(state, trial, f"unstable: {str(metrics.get('error') or 'a request failed')[:160]}")
    if int(metrics.get("quality") or 0) < int(baseline.get("quality") or 0):
        return _reject(state, trial, f"answers changed: {metrics.get('quality')} of the quality checks passed, "
                                     f"{baseline.get('quality')} before")
    gains = {}
    for name in ("decode", "prefill"):
        mine, base = metrics.get(f"{name}_tps"), baseline.get(f"{name}_tps")
        if isinstance(mine, (int, float)) and isinstance(base, (int, float)) and base > 0:
            gains[name] = mine / base - 1
    if len(gains) < 2:
        return _reject(state, trial, "not measured both ways")
    moved = METRIC.get(option, "both")
    wanted = ("decode", "prefill") if moved == "both" else (moved,)
    other = [name for name in gains if name not in wanted]
    better = max(gains[name] for name in wanted) >= GAIN and all(gains[name] > -SLOWER_OK for name in wanted)
    if better and all(gains[name] > -SLOWER_OK for name in other):
        state["good"], state["good_metrics"] = trial.to_dict(), dict(metrics)
        _log(state, "adopted", trial, ", ".join(f"{name} {value:+.1%}" for name, value in gains.items()))
        return "adopted"
    return _reject(state, trial, ", ".join(f"{name} {value:+.1%}" for name, value in gains.items())
                   + f" (needs +{GAIN:.0%} on {moved}, none slower than -{SLOWER_OK:.0%})")


def rollback(state: dict, why: str) -> None:
    """Today's options as the last good set again (the set that failed is never tried again)."""
    failed = good(state)
    if failed != Params():
        state.setdefault("tried", {})[failed.label] = f"rolled back: {why}"[:200]
    state["good"], state["good_metrics"] = {}, {}
    _log(state, "rolled back", failed, why)


def _reject(state: dict, trial: Params, why: str) -> str:
    state.setdefault("tried", {})[trial.label] = why[:200]
    _log(state, "rejected", trial, why)
    return "rejected"


def _settle(state: dict, why: str) -> None:
    state["settled"], state["trial"] = True, None
    _log(state, "settled", good(state), why)


def _log(state: dict, event: str, params: Params, why: str) -> None:
    state["history"] = (state.get("history") or [])[-29:] + [{"event": event, "params": params.label, "why": why}]


__all__ = ["GAIN", "MAX_TRIALS", "Params", "good", "judge", "new_state", "next_trial", "rollback", "space"]
