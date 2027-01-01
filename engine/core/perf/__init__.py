"""
Performance measurement of the engine itself (I217 M0): where the time of a turn goes and when the event loop stalls.
Measuring only: nothing here changes a prompt, an answer or a decision.

  phase_stats.py  rolling durations per named phase (the turn phases, any module that wants a timer): count, p50,
                  p90, max of the last turns; `PHASES.timed("turn.prepare")` around a phase
  loop_lag.py     the event-loop stall monitor: a heartbeat on the loop and a watchdog thread that logs the loop
                  thread's stack once when the heartbeat is late (performance.loop_lag_ms, 0 = off)
                  its IDLE_HEAP: the full garbage collection between chat turns, not inside them
                  (performance.gc_idle_collect, PERF-14)

GET /api/diagnostics/performance (owner only) returns them.
"""

from engine.core.perf.loop_lag import IDLE_HEAP, LoopLagMonitor, freeze_heap  # noqa: F401
from engine.core.perf.phase_stats import PHASES, PhaseStats  # noqa: F401
