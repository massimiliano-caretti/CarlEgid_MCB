"""
HS1, incident sounds through the hook of home safety (engine/assistant/home_safety/hearing.py):
  - the hook returns the very same config object while off;
  - a reading with a thud while armed logs a suspicion, labels only;
  - the cost per window of the event model, measured (no stall near 250 ms).
"""

from __future__ import annotations

import statistics
import time
from types import SimpleNamespace

from engine.assistant.home_safety import hearing as safety_hearing
from engine.assistant.home_safety import model, monitor
from engine.assistant.home_safety.signals import Signal
from engine.core.settings.home_safety import HomeSafetySettings

T0 = 1_760_000_000.0


def engine_settings(enabled: bool = True) -> SimpleNamespace:
    return SimpleNamespace(home_safety=HomeSafetySettings(enabled=enabled, sense_sounds=True),
                           paths=SimpleNamespace(data_dir=None))


def test_off_the_hook_returns_the_same_config():
    config = SimpleNamespace(hearing_classes=True)
    assert safety_hearing.with_incidents(config, engine_settings(False)) is config
    assert safety_hearing.with_incidents(config, engine_settings()).hearing_incidents is True


def test_a_thud_while_armed_is_logged_as_a_suspicion(tmp_path):
    settings = engine_settings()
    monitor.forget()
    monitor.monitor_for(tmp_path).arm(settings, True, "owner", T0)
    measures = {"hearing_status": "working", "incident_classes": {"incident.thud": 0.7}, "media_score": 0.0}
    [row] = safety_hearing.sensed(settings, tmp_path, measures, T0 + 1)
    assert row["decision"] == "suspicion" and row["signal"]["kind"] == "incident.thud"
    assert safety_hearing.sensed(engine_settings(False), tmp_path, measures, T0 + 500) == []
    text = (tmp_path / "home_safety" / "events.jsonl").read_text()
    assert "incident.thud" in text and "audio" not in text


# ---------------------------------------------------------------------------
# The cost per window (micro-benchmark; printed with -s)
# ---------------------------------------------------------------------------

def _median_us(function, repeats: int = 300) -> float:
    took = []
    for _ in range(repeats):
        started = time.perf_counter()
        function()
        took.append((time.perf_counter() - started) * 1e6)
    return statistics.median(took)


def test_the_cost_per_window_is_far_under_a_stall(tmp_path):
    state, config = model.ModelState(), HomeSafetySettings(enabled=True, sense_sounds=True)
    clock = iter(range(10 ** 6))
    decision = _median_us(lambda: model.decide(state, Signal("sound", "incident.thud", 0.8, T0 + next(clock) * 200),
                                                 config))
    settings = engine_settings()
    watch = monitor.Monitor(tmp_path)
    watch.arm(settings, True, "owner", T0)
    ticks = iter(range(10 ** 6))
    observe = _median_us(lambda: watch.observe(settings, [Signal("sound", "incident.thud", 0.8,
                                                                 T0 + next(ticks) * 200)], T0), repeats=200)
    print(f"\ndecide {decision:.1f} us, observe+log {observe:.1f} us")
    assert decision < 1_000 and observe < 20_000                                  # 250 ms = 250 000 us
