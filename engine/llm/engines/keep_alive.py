"""
How long a model stays loaded after its last request, from what this run measured of it (RT-7,
engines.adaptive_keep_alive, OFF by default; off = this module is never imported).

Off, the time is a constant: ollama.keep_alive (30m) sent with every Ollama request, llamacpp.idle_timeout_s (600 s)
for CarlEgid's own llama-server. On, the same configured value is the start and the fallback, and it moves only on
measured facts of the model:

  returns    the gaps between its requests (start to start, the newest GAPS_KEPT: an upper bound of the idle time);
             RETURN_SHARE of them came within quantile(gaps) x MARGIN
  load cost  its measured load seconds: the median of the live metrics' "load" histogram of its engine
             (engine/llm/speeds/inference_metrics.py: Ollama's load_duration, a llama-server start)
  size       its memory: Ollama's /api/ps size as last seen, the server's measured VRAM, else its weights
  pressure   MemAvailable below its size, or PSI memory "some" avg10 above PRESSURE_AVG10 (load_probe.memory)

decide():
  - configured 0 or "forever", fewer than MIN_GAPS gaps, or no measured load: the configured value, unchanged;
  - under pressure: min(configured, returns), never under FLOOR_S: freed sooner when the model usually comes back
    sooner, never kept longer than configured;
  - no pressure: max(configured, returns), at most CEILING x configured, only when a reload costs at least
    LOAD_WORTH_S (holding costs nothing then, and a reload that long is what the user waits for); else configured.
Ollama still evicts an idle model to load another one whatever its keep_alive, and CarlEgid's idle llama-server still
gives its VRAM to a load that needs it (backend_yield.py): a longer keep never blocks another model.

The keep_alive sent to Ollama for each model is remembered (sent_s): telling CarlEgid's own models from another
program's reads Ollama's expires_at back with it (external_turns._ours, ollama_owners.py).
"""

from __future__ import annotations

import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from typing import Any, Callable

from engine.llm.engines import LLAMACPP, METER_NAMES, OLLAMA as ENGINE_OLLAMA

# --------------------------------------------------------------------------- #
# The rule's constants (RT-10 measures them on this machine)
# --------------------------------------------------------------------------- #

MIN_GAPS = 5                    # fewer gaps of a model: its configured value
GAPS_KEPT = 32                  # the newest gaps per model
RETURN_SHARE = 0.9              # the keep covers this share of the measured returns
MARGIN = 1.1                    # ... with this margin
FLOOR_S = 60.0                  # never shorter (a tool or a permission dialog may take a minute between two steps)
CEILING = 4.0                   # never longer than this many times the configured value
LOAD_WORTH_S = 5.0              # a reload at least this long is worth keeping the model for
PRESSURE_AVG10 = 5.0            # PSI "some" avg10, %: the machine is short of memory (as page_cache_warm.py)
MAX_MODELS = 64                 # models tracked (the oldest dropped)
OLLAMA, LLAMA_SERVER = METER_NAMES[ENGINE_OLLAMA], METER_NAMES[LLAMACPP]    # the live metrics' engine names


@dataclass(frozen=True)
class KeepDecision:
    seconds: float | None           # None = forever (the configured value)
    reason: str                     # configured | returns | pressure
    numbers: dict[str, Any] = field(default_factory=dict)


# --------------------------------------------------------------------------- #
# The rule (pure)
# --------------------------------------------------------------------------- #

def quantile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, int(share * len(ordered) + 0.999999) - 1))]


def pressured(size_mb: float | None, available_mb: float | None, avg10: float | None) -> bool:
    return bool((size_mb and available_mb is not None and available_mb < size_mb)
                or (avg10 is not None and avg10 > PRESSURE_AVG10))


def decide(configured_s: float | None, gaps: list[float], load_s: float | None, size_mb: float | None,
           available_mb: float | None, avg10: float | None) -> KeepDecision:
    """The keep of one model (module docstring); the configured value whenever a fact is missing."""
    numbers = {"configured_s": configured_s, "gaps": len(gaps), "load_s": load_s, "size_mb": size_mb,
               "available_mb": available_mb, "pressure_avg10": avg10}
    if not configured_s or configured_s <= 0 or len(gaps) < MIN_GAPS or load_s is None:
        return KeepDecision(configured_s, "configured", numbers)
    returns = quantile(gaps, RETURN_SHARE) * MARGIN
    numbers["returns_s"] = round(returns, 1)
    if pressured(size_mb, available_mb, avg10):
        return KeepDecision(max(FLOOR_S, min(configured_s, returns)), "pressure", numbers)
    if load_s >= LOAD_WORTH_S and returns > configured_s:
        return KeepDecision(min(returns, configured_s * CEILING), "returns", numbers)
    return KeepDecision(configured_s, "configured", numbers)


# --------------------------------------------------------------------------- #
# The measured facts, per model
# --------------------------------------------------------------------------- #

def measured_load_s(engine: str, model: str) -> float | None:
    """The median load of the model on the engine in this run (None: never loaded long enough to count)."""
    from engine.llm.speeds import inference_metrics

    series = inference_metrics.metrics().series.get((engine, model))
    if series is None or not series.totals.get("loads"):
        return None
    return series.histograms["load"].quantile(0.5)


def _memory() -> dict[str, float | None]:
    from engine.llm.engines import load_probe

    return load_probe.memory()


class KeepAlivePolicy:
    """The gaps of every model and the keep last sent to Ollama for each (one per engine process: policy())."""

    def __init__(self, clock: Callable[[], float] = time.time, memory: Callable[[], dict] = _memory,
                 load_s: Callable[[str, str], float | None] = measured_load_s):
        self._clock, self._memory, self._load_s = clock, memory, load_s
        self._last: OrderedDict[tuple[str, str], float] = OrderedDict()
        self._gaps: dict[tuple[str, str], deque[float]] = {}
        self.sent: dict[str, float] = {}             # model -> seconds last sent to Ollama
        self.last: dict[tuple[str, str], KeepDecision] = {}

    def note_use(self, engine: str, model: str) -> None:
        """A request of the model starts now."""
        key, now = (engine, model), self._clock()
        previous = self._last.pop(key, None)
        if previous is not None and now > previous:
            self._gaps.setdefault(key, deque(maxlen=GAPS_KEPT)).append(now - previous)
        self._last[key] = now
        while len(self._last) > MAX_MODELS:
            dropped, _ = self._last.popitem(last=False)
            self._gaps.pop(dropped, None)

    def gaps(self, engine: str, model: str) -> list[float]:
        return list(self._gaps.get((engine, model), ()))

    def seconds(self, engine: str, model: str, configured_s: float | None, size_mb: float | None) -> KeepDecision:
        memory = self._memory() if configured_s and len(self.gaps(engine, model)) >= MIN_GAPS else {}
        decision = decide(configured_s, self.gaps(engine, model), self._load_s(engine, model), size_mb,
                          memory.get("available_mb"), memory.get("pressure_avg10"))
        self.last[(engine, model)] = decision
        return decision

    def ollama_keep_alive(self, model: str, configured: Any, loaded: Any = None) -> Any:
        """The keep_alive of an Ollama request about to be sent (its use noted): "<n>s", or the configured value
        unchanged. loaded: the client's last /api/ps answer ((time, models) or None), for the model's size."""
        from engine.llm.residency.external_turns import keep_alive_seconds

        self.note_use(OLLAMA, model)
        configured_s = keep_alive_seconds(configured)
        decision = self.seconds(OLLAMA, model, configured_s, _ps_size_mb(loaded, model))
        if decision.reason == "configured" or decision.seconds is None:
            self.sent.pop(model, None)
            return configured
        self.sent[model] = float(int(decision.seconds))
        return f"{int(decision.seconds)}s"

    def idle_s(self, model: str, configured_s: float, size_mb: float | None) -> float:
        """llama-server: the idle timeout of the running server of `model` (configured 0 = never: unchanged)."""
        decision = self.seconds(LLAMA_SERVER, model, configured_s or None, size_mb)
        return float(decision.seconds) if decision.seconds else float(configured_s or 0)


def _ps_size_mb(loaded: Any, model: str) -> float | None:
    try:
        entries = loaded[1] if loaded else ()
        entry = next((e for e in entries if model in (e.get("name"), e.get("model"))), None)
        return int(entry.get("size") or 0) / (1 << 20) or None if entry else None
    except (TypeError, IndexError, AttributeError, ValueError):
        return None


_POLICY: list[KeepAlivePolicy] = []


def policy() -> KeepAlivePolicy:
    if not _POLICY:
        _POLICY.append(KeepAlivePolicy())
    return _POLICY[0]


def sent_s(model: str) -> float | None:
    """The keep_alive (s) last sent to Ollama for the model when it was not the configured one (None: configured)."""
    return policy().sent.get(model) if _POLICY else None


def reset() -> None:
    """Tests: a fresh policy."""
    _POLICY.clear()
